"""Exercise real SQL transactions and worker recovery, without a live model or cloud."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import database, jobs, learning, main, storage
from app.core.config import settings
from app.models import (
    LectureNote,
    ProcessingJob,
    Slide,
    SlideExtractionJob,
    User,
    Video,
)
from app.security import create_access_token
from app.services import slide_pipeline


@pytest.fixture
def queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sessionmaker]:
    engine = database.build_engine(f"sqlite:///{(tmp_path / 'queue.db').as_posix()}")
    sessions = sessionmaker(autoflush=False, bind=engine)
    monkeypatch.setattr(database, "engine", engine)
    for module in (jobs, main, database):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    monkeypatch.setattr(settings, "job_max_attempts", 2)
    monkeypatch.setattr(settings, "job_lease_seconds", 15)
    monkeypatch.setattr(settings, "job_timeout_seconds", 30)
    database.init_db(engine)
    with sessions.begin() as db:
        db.add(User(id="u", email="worker@example.org", password_hash="unused"))
        db.add(Video(id="v", user_id="u", title="Lecture", source_type="upload", status="queued"))
    yield sessions
    engine.dispose()


def test_concurrent_bootstrap_and_claim_have_one_winner(queue: sessionmaker) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: jobs.resume_jobs(), range(4)))
        leases = list(pool.map(lambda _: jobs.claim(), range(4)))
    (winner,) = [lease for lease in leases if lease]
    jobs.resume_jobs()
    with queue() as db:
        job = db.get(ProcessingJob, "v")
        assert (job.status, job.attempts, job.lease_token) == ("running", 1, winner.token)


def test_deadline_caps_renewal_and_fences_stale_writer(
    queue: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 100
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: now))
    jobs.resume_jobs()
    first = jobs.claim()
    now = 110
    assert jobs.heartbeat(first)
    now = 120
    assert jobs.claim() is None
    assert jobs.heartbeat(first)
    with queue() as db:
        assert db.get(ProcessingJob, "v").lease_until == 130
    now = 130
    assert not jobs.heartbeat(first)
    second = jobs.claim()
    assert second and first.token != second.token
    context = jobs._current.set(first)
    try:
        with jobs.worker_session() as stale:
            stale.get(Video, "v").title = "Obsolete result"
            with pytest.raises(jobs.LeaseLost):
                stale.commit()
    finally:
        jobs._current.reset(context)
    jobs.finish(first, RuntimeError("late error"))
    with queue() as db:
        assert db.get(Video, "v").title == "Lecture"
        assert db.get(ProcessingJob, "v").lease_token == second.token


@pytest.mark.parametrize("published", [True, False])
def test_crash_on_last_attempt_reconciles_committed_results(
    queue: sessionmaker, monkeypatch: pytest.MonkeyPatch, published: bool
) -> None:
    monkeypatch.setattr(settings, "job_max_attempts", 1)
    jobs.resume_jobs()
    assert jobs.claim()
    with queue.begin() as db:
        db.get(ProcessingJob, "v").lease_until = 1
        if published:
            db.get(Video, "v").status = "ready"
    assert jobs.claim() is None
    with queue() as db:
        job = db.get(ProcessingJob, "v")
        assert job.status == ("completed" if published else "failed")
        assert job.error_code == (None if published else "lease_expired")
        assert job.attempts == 1 and job.lease_token is None
        assert db.get(Video, "v").status == ("ready" if published else "failed")


def test_retry_backoff_and_terminal_failure_are_durable(
    queue: sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 100
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: now))
    with queue.begin() as db:
        db.add(SlideExtractionJob(id="b", user_id="u", video_id="v"))

    def fail(*args: object) -> None:
        raise OSError("private path")

    monkeypatch.setattr(main, "process_jobs", fail)
    jobs.resume_jobs()
    assert jobs.run_next()
    jobs.resume_jobs()
    assert not jobs.run_next()
    with queue() as db:
        job = db.get(ProcessingJob, "v")
        assert (job.status, job.available_at, job.error_code) == ("retrying", 105, "OSError")
        assert db.get(Video, "v").status == "queued"
        assert db.get(SlideExtractionJob, "b").status == "pending"
    now = 105
    assert jobs.run_next()
    with queue() as db:
        assert db.get(ProcessingJob, "v").status == "failed"
        video = db.get(Video, "v")
        assert video.status == "failed" and "private path" not in video.error_message
        assert db.get(SlideExtractionJob, "b").status == "failed"


def test_noop_cannot_mark_unfinished_outputs_complete(queue: sessionmaker) -> None:
    jobs.resume_jobs()
    jobs.finish(jobs.claim())
    with queue() as db:
        job = db.get(ProcessingJob, "v")
        assert (job.status, job.error_code) == ("retrying", "incomplete_result")


@pytest.mark.parametrize("cancel", [True, False], ids=["cancel-during-pdf", "lost-commit-receipt"])
def test_gallery_publication_survives_interruption(
    queue: sessionmaker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    from test_api_slides import create_mini_video

    monkeypatch.setattr(slide_pipeline, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(slide_pipeline, "SLIDES_DIR", tmp_path / "slides")
    create_mini_video(str(tmp_path / "clip.mp4"))
    gallery = slide_pipeline.get_video_slides_dir("u", "v")
    Image.new("RGB", (32, 24), "red").save(gallery / "original.jpg")
    with queue.begin() as db:
        video = db.get(Video, "v")
        video.status, video.media_filename = "ready", "clip.mp4"
        db.add(
            Slide(
                video_id="v",
                user_id="u",
                image_filename="original.jpg",
                slide_index=1,
                timestamp_seconds=1,
                timestamp_formatted="00:00:01",
            )
        )
        db.add(LectureNote(video_id="v", language="hi", signature="old", content={"title": "Algebra"}))
    with TestClient(main.app) as client:
        client.headers["Authorization"] = "Bearer " + create_access_token("u")
        base = "/api/videos/v/slides"
        admission = client.post(base + "/extract", json={}).json()
        assert client.post(base + "/extract", json={}).json()["job_id"] == admission["job_id"]
        canceled = []
        disconnected = threading.Event()

        def cancel_during_export(*args: object, **kwargs: object) -> None:
            canceled.append(client.post(base + "/cancel").json())

        def simulate_lost_receipt() -> Session:
            db = jobs.worker_session()

            @event.listens_for(db, "after_commit")
            def disconnect(session: Session) -> None:
                if any(
                    isinstance(obj, SlideExtractionJob) and vars(obj).get("status") == "completed"
                    for obj in session.identity_map.values()
                ):
                    disconnected.set()
                    raise SQLAlchemyError("Simulated loss of COMMIT acknowledgement")

            return db

        if cancel:
            monkeypatch.setattr(slide_pipeline, "generate_slide_pdf", cancel_during_export)
        else:
            monkeypatch.setattr(slide_pipeline, "worker_session", simulate_lost_receipt)
        assert jobs.run_next()
        assert client.get(base + "/status").json()["status"] == ("cancelled" if cancel else "completed")
    with queue() as db:
        if cancel:
            assert canceled == [{"cancelled": 1}]
            assert db.get(ProcessingJob, "v").status == "canceled"
            assert db.query(Slide).one().image_filename == "original.jpg"
            assert db.query(LectureNote).one().signature == "old"
            assert [path.name for path in gallery.iterdir()] == ["original.jpg"]
        else:
            assert disconnected.is_set()
            assert db.get(ProcessingJob, "v").status == "completed"
            assert db.query(Slide).count()
            assert all((gallery / slide.image_filename).is_file() for slide in db.query(Slide))
            assert (gallery / db.query(SlideExtractionJob).one().pdf_filename).is_file()


def test_shutdown_does_not_admit_more_work(monkeypatch: pytest.MonkeyPatch) -> None:
    stop = threading.Event()
    calls = []
    monkeypatch.setattr(learning, "expire_tasks", lambda: None)
    monkeypatch.setattr(learning, "run_learning", stop.set)
    monkeypatch.setattr(jobs, "run_next", lambda: calls.append("media"))
    monkeypatch.setattr(storage, "sync_one", lambda: calls.append("storage"))
    jobs.serve(stop)
    assert calls == []
