"""Exercise the real storage adapter against an in-process HTTP transport only."""

from __future__ import annotations

import io
import json
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from app import storage
from app.core.config import settings
from app.database import SessionLocal, build_engine, init_db
from app.models import StoredObject, User, Video
from app.security import create_access_token
from app.services import slide_pipeline

ORIGIN = "https://storage.example.invalid"
OBJECT = "owner/lesson/media/lesson.mp4"
SAMPLE = b"\x00\x00\x00\x18ftypisom" + bytes(1024)


@pytest.fixture
def cloud(monkeypatch: pytest.MonkeyPatch) -> Iterator[Mock]:
    monkeypatch.setattr(settings, "storage_backend", "supabase")
    monkeypatch.setattr(settings, "supabase_url", ORIGIN)
    monkeypatch.setattr(settings, "supabase_bucket", "test-bucket")
    monkeypatch.setattr(settings, "supabase_service_role_key", SecretStr("sb_secret_synthetic"))
    monkeypatch.setattr(settings, "supabase_max_object_mb", 1)
    handler = Mock()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        monkeypatch.setattr(
            storage,
            "httpx",
            SimpleNamespace(request=client.request, stream=client.stream, HTTPError=httpx.HTTPError),
        )
        yield handler


def test_local_only_never_calls_cloud(lecture: tuple[TestClient, str]) -> None:
    client, _ = lecture
    response = client.post("/api/uploads", json={"filename": "lesson.mp4", "size_bytes": 12})
    assert response.status_code == 409
    with pytest.raises(storage.StorageError, match="disabled"):
        storage.bucket()
    assert not storage.sync_one()


@pytest.mark.parametrize(
    "origin", ["http://example.invalid", ORIGIN + "/other", "https://id@host", ORIGIN + "?q=x"]
)
def test_invalid_origin_fails_before_network(
    cloud: Mock, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setattr(settings, "supabase_url", origin)
    with pytest.raises(storage.StorageError, match="secure"):
        storage.bucket()
    cloud.assert_not_called()


@pytest.mark.parametrize("body", [{"public": True}, {}, None, "malformed"])
def test_bucket_must_be_private(cloud: Mock, body: object) -> None:
    cloud.return_value = httpx.Response(200, json=body)
    with pytest.raises(storage.StorageError):
        storage.bucket().verify_private()


def test_signatures_are_scoped_to_exact_object(cloud: Mock) -> None:
    store = storage.bucket()
    for key in ["../external", "/bad", "folder/../image.jpg", "file?query", r"dir\other"]:
        with pytest.raises(storage.StorageError):
            store.sign(key)
    cloud.assert_not_called()
    for url in (
        "https://other.invalid/?token=wrong",
        "/object/sign/test-bucket/other?token=wrong",
        f"/object/sign/test-bucket/{OBJECT}?token=",
    ):
        cloud.return_value = httpx.Response(200, json={"signedURL": url})
        with pytest.raises(storage.StorageError, match="signature"):
            store.sign(OBJECT)
    cloud.return_value = httpx.Response(403, text="sensitive provider detail")
    with pytest.raises(storage.StorageError, match="unavailable") as caught:
        store.sign(OBJECT)
    assert "sensitive" not in str(caught.value)


def test_signed_upload_and_delete_http_contract(cloud: Mock, tmp_path: Path) -> None:
    store = storage.bucket()
    cloud.return_value = httpx.Response(200, json={"public": False})
    store.verify_private()
    request = cloud.call_args.args[0]
    assert request.url.path == "/storage/v1/bucket/test-bucket"
    assert "authorization" not in request.headers and request.headers["apikey"] == "sb_secret_synthetic"
    temp = tmp_path / "lesson.mp4"
    temp.write_bytes(SAMPLE)
    cloud.return_value = httpx.Response(200, json={})
    store.put(OBJECT, temp)
    request = cloud.call_args.args[0]
    assert request.url.path == f"/storage/v1/object/test-bucket/{OBJECT}"
    assert request.headers["x-upsert"] == "true" and request.content == SAMPLE
    assert request.headers["content-length"] == str(len(SAMPLE))
    cloud.return_value = httpx.Response(404)
    store.remove(OBJECT)
    request = cloud.call_args.args[0]
    assert request.method == "DELETE" and json.loads(request.content) == {"prefixes": [OBJECT]}
    temp.write_bytes(bytes(1024**2 + 1))
    with pytest.raises(storage.StorageError, match="limit"):
        store.put(OBJECT, temp)
    cloud.return_value = httpx.Response(200, stream=httpx.ByteStream(SAMPLE))
    output = io.BytesIO()
    with pytest.raises(storage.StorageError, match="reserved size"):
        store.download(OBJECT, output, len(SAMPLE) - 1)
    assert output.tell() <= len(SAMPLE) - 1


@pytest.fixture
def outbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cloud: Mock) -> Iterator[sessionmaker]:
    db = build_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    init_db(db)
    sessions = sessionmaker(db)
    monkeypatch.setattr(storage, "SessionLocal", sessions)
    monkeypatch.setattr(slide_pipeline, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(slide_pipeline, "SLIDES_DIR", tmp_path / "slides")
    try:
        yield sessions
    finally:
        db.dispose()


def test_outbox_retries_and_retires_only_old_boards(
    outbox: sessionmaker, cloud: Mock, tmp_path: Path
) -> None:
    video = Video(id="lesson", user_id="owner")
    media = tmp_path / "lesson.mp4"
    media.write_bytes(SAMPLE)
    folder = slide_pipeline.get_video_slides_dir("owner", "lesson") / "run-1"
    folder.mkdir()
    board = folder / "original.jpg"
    board.write_bytes(b"image")
    with outbox.begin() as db:
        storage.mirror(db, video, "media", media.name, media)
    cloud.return_value = httpx.Response(503)
    assert storage.sync_one()
    assert not storage.sync_one()
    with outbox.begin() as db:
        row = db.get(StoredObject, OBJECT)
        assert row.attempts == 1 and row.state == "upload" and row.due > time.time()
        row.due = 0
    cloud.side_effect = lambda req: httpx.Response(200, json={})
    assert storage.sync_one()
    with outbox.begin() as db:
        assert db.get(StoredObject, OBJECT).state == "available"
        storage.mirror(db, video, "boards", "run-1/original.jpg", board)
    assert storage.sync_one()
    assert cloud.call_args.args[0].content == board.read_bytes()
    with outbox.begin() as db:
        storage.retire(db, video, boards_only=True)
    assert storage.sync_one()
    assert not storage.sync_one()
    with outbox.begin() as db:
        assert db.scalars(select(StoredObject.key)).all() == [OBJECT]
        storage.retire(db, video)
    assert storage.sync_one()
    with outbox() as db:
        assert db.get(StoredObject, OBJECT) is None
    assert media.read_bytes() == SAMPLE


def test_retiring_an_inflight_put_keeps_cleanup_durable(
    outbox: sessionmaker, cloud: Mock, tmp_path: Path
) -> None:
    video = Video(id="lesson", user_id="owner")
    media = tmp_path / "lesson.mp4"
    media.write_bytes(SAMPLE)
    with outbox.begin() as db:
        storage.mirror(db, video, "media", media.name, media)

    def racing_put(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        with outbox.begin() as db:
            storage.retire(db, video)
        assert not storage.sync_one()
        return httpx.Response(200, json={})

    cloud.side_effect = racing_put
    assert storage.sync_one()
    with outbox.begin() as db:
        row = db.get(StoredObject, OBJECT)
        assert row.state == "delete"
        row.due = 0
    cloud.side_effect = lambda req: httpx.Response(200, json={})
    assert storage.sync_one()
    assert cloud.call_args.args[0].method == "DELETE"
    assert not storage.sync_one()


def test_cleanup_cannot_reactivate_expired_reservation(outbox: sessionmaker, cloud: Mock) -> None:
    key = "owner/reservation/incoming/source.mp4"
    with outbox.begin() as db:
        db.add(
            StoredObject(
                key=key, user_id="owner", video_id="reservation", state="ticket", due=0, size_bytes=1
            )
        )
    cloud.return_value = httpx.Response(503)
    assert storage.sync_one()
    with outbox() as db:
        row = db.get(StoredObject, key)
        assert row.state == "spent" and row.due > time.time()


@pytest.mark.parametrize("key", ["another/lesson/media/lesson.mp4", "owner/lesson/media/other.mp4"])
def test_outbox_rejects_cross_owner_objects(
    outbox: sessionmaker, cloud: Mock, key: str, tmp_path: Path
) -> None:
    (tmp_path / "other.mp4").write_bytes(SAMPLE)
    (tmp_path / "lesson.mp4").write_bytes(SAMPLE)
    with outbox.begin() as db:
        db.add(
            StoredObject(
                key=key, user_id="owner", video_id="lesson", state="upload", due=0, size_bytes=len(SAMPLE)
            )
        )
    assert storage.sync_one()
    cloud.assert_not_called()


def test_private_reservation_admission_mirror_and_owner_delete(
    lecture: tuple[TestClient, str], cloud: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The app starts in local mode before the mocked cloud adapter is enabled.
    client, _ = lecture
    owner = client.get("/api/auth/me").json()["id"]
    guest = str(uuid.uuid4())
    with SessionLocal.begin() as db:
        db.add(User(id=guest, email=f"{guest}@example.org", password_hash="synthetic"))
    outsider = {"Authorization": f"Bearer {create_access_token(guest)}"}
    monkeypatch.setattr(settings, "slides_enabled", False)
    monkeypatch.setattr(settings, "max_active_jobs_per_user", 1)

    def transport(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/storage/v1")
        if path.startswith("/object/upload/sign/"):
            return httpx.Response(200, json={"url": path + "?token=mock.signature"})
        if path.startswith("/object/sign/"):
            assert json.loads(req.content) == {"expiresIn": 120}
            return httpx.Response(200, json={"signedURL": path + "?token=mock.signature"})
        if path.startswith("/object/authenticated/"):
            return httpx.Response(200, stream=httpx.ByteStream(SAMPLE))
        return httpx.Response(200, json={})

    cloud.side_effect = transport
    body = {"filename": "test.mp4", "size_bytes": len(SAMPLE)}
    assert client.post("/api/uploads", json={**body, "size_bytes": 1024**2 + 1}).status_code == 413
    ticket = client.post("/api/uploads", json=body).json()
    assert ticket["object"] == f"{owner}/{ticket['upload_id']}/incoming/source.mp4"
    assert ticket["url"].startswith(ORIGIN + "/storage/v1/object/upload/sign/test-bucket/")
    assert ticket["chunk_bytes"] == 6 * 1024**2
    assert client.post("/api/uploads", json=body).status_code == 429
    finish = f"/api/uploads/{ticket['upload_id']}/complete"
    assert client.post(finish, headers=outsider).status_code == 404
    assert cloud.call_count == 1
    admission = client.post(finish)
    assert admission.status_code == 200 and admission.json()["status"] == "queued"
    assert client.post(finish).status_code == 404
    video = f"/api/videos/{admission.json()['id']}"
    assert client.post(video + "/media-link").status_code == 409
    assert storage.sync_one()
    assert client.post(video + "/media-link", headers=outsider).status_code == 404
    link = client.post(video + "/media-link").json()
    assert link["expires_in"] == 120 and "/object/sign/test-bucket/" + owner in link["url"]
    assert client.delete(video).status_code == 200
    assert storage.sync_one()
    assert cloud.call_args.args[0].method == "DELETE"
    with SessionLocal.begin() as db:
        assert db.get(StoredObject, ticket["object"]).state == "spent"
        db.execute(delete(StoredObject).where(StoredObject.user_id == owner))
