"""Local migration tests plus opt-in checks on a disposable pgvector database."""

import os
import uuid
from hashlib import sha256

import pytest
from sqlalchemy import JSON, event, inspect, null, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.copy_database import MigrationError, copy_snapshot
from app.core.config import settings
from app.database import build_engine, init_db
from app.migrations import LEDGER, STEPS, upgrade
from app.models import (
    BoardVector,
    Chapter,
    ChatMessage,
    LearningTask,
    LectureNote,
    ProcessingJob,
    Slide,
    SlideExtractionJob,
    StoredObject,
    TranscriptChunk,
    TranscriptSegment,
    User,
    Video,
)
from app.services import rag


def _vector(first=1.0):
    return [first, 1.0 - first] + [0.0] * (settings.embedding_dimensions - 2)


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "lecture snapshot.db"
    source = build_engine(f"sqlite:///{path.as_posix()}")
    init_db(source)
    with Session(source) as db:
        db.add(User(id="u", email="test@example.org", password_hash="synthetic-test"))
        db.add(
            Video(
                id="v",
                user_id="u",
                source_type="upload",
                title="गणित",
                original_segments=[{"start": 3, "text": "x = 2"}],
                size_bytes=2**32 + 1,
            )
        )
        db.flush()
        db.add(
            TranscriptSegment(
                id=51,
                video_id="v",
                segment_index=0,
                text="x = 2",
                start=3,
                end=5,
                confidence=0.82,
                words=[{"word": "x", "start": 3}],
            )
        )
        db.add(
            TranscriptChunk(
                id=70, video_id="v", chunk_index=0, text="x = 2", start=3, end=5, embedding=_vector()
            )
        )
        db.add(ChatMessage(video_id="v", user_id="u", content="test", role="user", sources=JSON.NULL))
        db.add(ChatMessage(video_id="v", user_id="u", content="second", role="assistant", sources=null()))
        db.add(LectureNote(video_id="v", language="hi", signature="s", content={"sections": []}))
        db.add(Chapter(video_id="v", title="First", start=0, end=10))
        db.add(
            StoredObject(key="u/v/file", user_id="u", video_id="v", state="pending", size_bytes=2**32, due=1)
        )
        db.add(ProcessingJob(video_id="v", speech=True, status="pending", available_at=123))
        db.add(
            LearningTask(
                id="task",
                video_id="v",
                user_id="u",
                action="summary",
                arguments={"lang": "hi"},
                status="pending",
                created=1,
                expires=2000,
                result=None,
            )
        )
        db.add(
            Slide(
                id=41,
                video_id="v",
                user_id="u",
                slide_index=1,
                timestamp_seconds=12,
                timestamp_formatted="00:12",
                image_filename="fixture.jpg",
                ocr_text="x + y",
            )
        )
        db.flush()
        db.add(BoardVector(slide_id=41, embedding=_vector(0.3)))
        db.commit()
    source.dispose()
    return path


def test_snapshot_preserves_rows_and_refuses_populated_target(snapshot, tmp_path):
    before = sha256(snapshot.read_bytes()).digest()
    counts = copy_snapshot(snapshot)
    assert counts["videos"] == counts["lecture_notes"] == 1
    target = build_engine(f"sqlite:///{(tmp_path / 'rehearsal.db').as_posix()}")
    try:
        assert copy_snapshot(snapshot, target) == counts
        with pytest.raises(MigrationError, match="empty"):
            copy_snapshot(snapshot, target)
        init_db(target)
        with Session(target) as db:
            assert db.get(User, "u").password_hash == "synthetic-test"
            assert db.get(Video, "v").size_bytes == 2**32 + 1
            assert db.get(Video, "v").original_segments == [{"start": 3, "text": "x = 2"}]
            assert db.get(BoardVector, 41).embedding == _vector(0.3)
            assert db.get(LectureNote, ("v", "hi")).content == {"sections": []}
            assert rag.transcript_segments(db, "v", include_quality=True)[0]["confidence"] == 0.82
            assert "words" not in rag.transcript_segments(db, "v")[0]
            assert db.scalar(text(f"SELECT count(*) FROM {LEDGER}")) == len(STEPS)
        assert sha256(snapshot.read_bytes()).digest() == before
    finally:
        target.dispose()


@pytest.mark.parametrize("invalid", ["[1.0]", "null"])
def test_bad_vector_rolls_back_whole_copy(snapshot, tmp_path, invalid):
    source = build_engine(f"sqlite:///{snapshot.as_posix()}")
    with source.begin() as conn:
        conn.execute(text("UPDATE board_vectors SET embedding=:value"), {"value": invalid})
    source.dispose()
    target = build_engine(f"sqlite:///{(tmp_path / 'rehearsal.db').as_posix()}")
    try:
        with pytest.raises(MigrationError, match="dimension"):
            copy_snapshot(snapshot, target)
        assert inspect(target).get_table_names() == []
    finally:
        target.dispose()


def test_unknown_tables_refuse_loss(snapshot):
    source = build_engine(f"sqlite:///{snapshot.as_posix()}")
    with source.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE future_records (id INTEGER PRIMARY KEY)")
    source.dispose()
    with pytest.raises(MigrationError, match="unknown tables"):
        copy_snapshot(snapshot)


def test_asset_rehearsal_verifies_replica_and_backfills_size(snapshot, tmp_path):
    source = build_engine(f"sqlite:///{snapshot.as_posix()}")
    with Session(source) as db:
        video = db.get(Video, "v")
        video.media_filename, video.size_bytes = "v.mp4", None
        db.commit()
    source.dispose()
    original, replica = tmp_path / "original", tmp_path / "replica"
    for root in (original, replica):
        (root / "uploads").mkdir(parents=True)
        (root / "uploads/v.mp4").write_bytes(b"synthetic")
        (root / "slides/u/v").mkdir(parents=True)
        (root / "slides/u/v/fixture.jpg").write_bytes(b"still")
    before = sha256(snapshot.read_bytes()).digest()
    target = build_engine("sqlite://")
    counts = copy_snapshot(snapshot, target, assets_root=original, replica_root=replica)
    assert counts["verified_files"] == 2 and counts["measured_legacy_uploads"] == 1
    with Session(target) as db:
        assert db.get(Video, "v").size_bytes == 9
    target.dispose()
    assert sha256(snapshot.read_bytes()).digest() == before
    (replica / "slides/u/v/fixture.jpg").write_bytes(b"other")
    with pytest.raises(MigrationError, match="Replica differs"):
        copy_snapshot(snapshot, assets_root=original, replica_root=replica)
    (original / "uploads/v.mp4").unlink()
    with pytest.raises(MigrationError, match="missing"):
        copy_snapshot(snapshot, assets_root=original)


@pytest.mark.parametrize("kind", ["identifier", "media", "job", "owner"])
def test_reject_unsafe_snapshot_references(snapshot, kind):
    source = build_engine(f"sqlite:///{snapshot.as_posix()}")
    with Session(source) as db:
        db.add(User(id="other", email="guest@example.org", password_hash="test"))
        db.add(Video(id="lecture", user_id="other", title="Other", source_type="upload"))
        db.flush()
        if kind == "identifier":
            db.get(LearningTask, "task").id = "../outside"
        elif kind == "media":
            db.get(Video, "v").media_filename = "lecture.mp4"
        elif kind == "job":
            db.add(SlideExtractionJob(id="board", video_id="lecture", user_id="other"))
            db.get(ProcessingJob, "v").slide_job_id = "board"
        else:
            db.get(Slide, 41).user_id = "other"
        db.commit()
    source.dispose()
    with pytest.raises(MigrationError, match="identifier|filename|different lecture|Owner mismatch"):
        copy_snapshot(snapshot)


def test_legacy_additions_unique_per_owner_and_version_guard():
    db = build_engine("sqlite://")
    with db.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE videos (id TEXT PRIMARY KEY, user_id TEXT NOT NULL)")
        conn.exec_driver_sql("INSERT INTO videos VALUES ('1','alice'), ('2','alice'), ('3','bob')")
        conn.exec_driver_sql("CREATE TABLE transcript_segments (id INT PRIMARY KEY)")
        upgrade(conn)
        upgrade(conn)
        assert (
            conn.exec_driver_sql("SELECT COUNT(*) FROM videos WHERE original_segments IS NULL").scalar_one()
            == 3
        )
        assert {"confidence", "words"} <= {
            c["name"] for c in inspect(conn).get_columns("transcript_segments")
        }
        conn.exec_driver_sql("UPDATE videos SET content_sha256='a' WHERE id IN ('1','3')")
        with pytest.raises(IntegrityError):
            conn.exec_driver_sql("UPDATE videos SET content_sha256='a' WHERE id='2'")
        conn.exec_driver_sql(f"INSERT INTO {LEDGER} (version) VALUES (999)")
        with pytest.raises(RuntimeError, match="ledger"):
            upgrade(conn)
    db.dispose()


def test_postgres_pool_is_bounded():
    db = build_engine("postgresql://localhost/test")
    try:
        assert db.url.drivername == "postgresql+psycopg"
        assert db.pool.size() == settings.db_pool_size
        assert db.pool.timeout() == settings.db_pool_timeout_seconds
    finally:
        db.dispose()


@pytest.fixture
def postgres():
    url = os.getenv("VM_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set VM_TEST_POSTGRES_URL to a disposable PostgreSQL + pgvector database")
    admin = build_engine(url)
    schema = "vm_test_" + uuid.uuid4().hex
    with admin.begin() as conn:
        conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    db = build_engine(url)

    @event.listens_for(db, "connect")
    def isolate_schema(raw, _):
        raw.execute(f"SET search_path TO {schema}, public")
        raw.commit()

    try:
        yield db
    finally:
        db.dispose()
        with admin.begin() as conn:
            # This UUID schema was created above, never use a supplied identifier.
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


def test_postgres_copy_sequence_and_scoped_vector_search(snapshot, postgres, monkeypatch):
    assert copy_snapshot(snapshot, postgres)["transcript_chunks"] == 1
    init_db(postgres)
    with postgres.connect() as conn:
        indexes = set(
            conn.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname=current_schema()")).scalars()
        )
        assert {"ix_board_vectors_cosine", "ix_transcript_chunks_cosine"} <= indexes
    monkeypatch.setattr(rag, "embed_texts", lambda inputs: [_vector() for _ in inputs])
    with Session(postgres) as db:
        assert db.get(Video, "v").title == "गणित"
        assert db.get(StoredObject, "u/v/file").size_bytes == 2**32
        assert db.get(ProcessingJob, "v").available_at == 123
        assert db.get(LearningTask, "task").arguments == {"lang": "hi"}
        assert db.scalar(select(LearningTask.id).where(LearningTask.result.is_(None))) == "task"
        assert db.get(TranscriptSegment, 51).words == [{"word": "x", "start": 3}]
        assert db.get(ChatMessage, 1).sources is None
        assert db.scalars(select(ChatMessage.id).where(ChatMessage.sources.is_(None))).all() == [2]
        db.add(User(id="other", email="elsewhere@example.org", password_hash="unused"))
        db.add(Video(id="elsewhere", user_id="other", source_type="upload", title="Other"))
        db.flush()
        other = TranscriptChunk(
            video_id="elsewhere", chunk_index=0, text="private", start=3, end=5, embedding=_vector()
        )
        db.add(other)
        for i in range(40):
            db.add(
                TranscriptChunk(
                    video_id="v",
                    chunk_index=i + 1,
                    text="filler",
                    start=20 + i,
                    end=21 + i,
                    embedding=_vector(0),
                )
            )
        db.commit()
        assert other.id > 70
        rows = rag.retrieve(db, "v", "unrelated")
        assert [r["text"] for r in rows] == ["x = 2", "x + y"]
        assert rows[0]["start"] == 3 and rows[1]["slide_id"] == 41
        assert not rag.retrieve(db, "nonexistent", "unrelated")
        assert all(x["end"] > 10 for x in rag.retrieve(db, "v", "after chapter 1"))
        db.get(Slide, 41).included = False
        db.commit()
        assert [x["text"] for x in rag.retrieve(db, "v", "unrelated")] == ["x = 2"]
        assert db.scalar(select(User.id).where(User.id == "u")) == "u"
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text("UPDATE transcript_chunks SET embedding = NULL WHERE video_id='v'"))


def test_postgres_client_grants_fail_closed(postgres, monkeypatch):
    from app import database

    with postgres.connect() as conn:
        # Simulate a client role with privileges, without creating roles on the server.
        monkeypatch.setattr(
            database, "DATA_API_ROLES", (conn.exec_driver_sql("SELECT current_user").scalar_one(),)
        )
    with pytest.raises(RuntimeError, match="Data API grants"):
        init_db(postgres)
    assert inspect(postgres).get_table_names() == []
