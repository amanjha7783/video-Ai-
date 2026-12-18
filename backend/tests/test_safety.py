import socket
import uuid

import pytest
from sqlalchemy import create_engine

from app.core.config import settings
from app.database import SessionLocal
from app.migrations import upgrade
from app.models import SlideExtractionJob
from app.services.providers.direct_url import DirectUrlProvider
from app.services.slide_pipeline import run_slide_extraction_job


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/clip.mp4",
        "http://[::1]/clip.webm",
        "http://169.254.169.254/clip.mp4",
        "https://user:pass@example.org/video.mp4",
        "file:///tmp/clip.mp4",
        "https://notvimeo.com/123",
    ],
)
def test_reject_private_or_invalid_urls(lecture, url):
    client, _ = lecture
    assert client.post("/api/videos/process-url", json={"url": url}).status_code == 400


def test_mixed_dns_answers(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *args: [(0, 0, 0, "", (ip, 443)) for ip in ("8.8.8.8", "10.1.1.1")]
    )
    with pytest.raises(ValueError):
        DirectUrlProvider().get_metadata("https://example.com/clip.mp4")


def test_oversized_upload(lecture, monkeypatch):
    client, _ = lecture
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    response = client.post("/api/videos/upload", files={"file": ("movie.mp4", b"x" * (1024**2 + 1), "video/mp4")})
    assert response.status_code == 413


def test_scoped_ticket(lecture):
    client, base = lecture
    ticket = client.post(base + "/media-ticket").json()["token"]
    sid = client.get(base + "/slides").json()["slides"][0]["id"]
    assert (
        client.get(
            base + f"/slides/{sid}/image", params={"token": ticket}, headers={"Authorization": ""}
        ).status_code
        == 200
    )
    assert client.get("/api/videos/another/media", params={"token": ticket}).status_code == 401
    assert client.get("/api/videos", headers={"Authorization": "Bearer " + ticket}).status_code == 401


def test_pending_cancel_preserves_gallery(lecture):
    client, base = lecture
    vid, jid = base.split("/")[-1], str(uuid.uuid4())
    with SessionLocal() as db:
        db.add(
            SlideExtractionJob(
                id=jid, video_id=vid, user_id=client.get("/api/auth/me").json()["id"], status="pending"
            )
        )
        db.commit()
    assert client.post(base + "/slides/cancel").json()["cancelled"] == 1
    run_slide_extraction_job(vid, jid)
    assert client.get(base + "/slides/status").json()["status"] == "cancelled"
    assert len(client.get(base + "/slides").json()["slides"]) == 3


def test_additive_migration_keeps_old_rows():
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE slides (id INT)")
        conn.exec_driver_sql("INSERT INTO slides VALUES (7)")
        upgrade(conn)
        upgrade(conn)
        assert conn.exec_driver_sql("SELECT id, included FROM slides").one() == (7, 1)


def test_provider_limit_covers_separate_streams():
    from app.services.providers.base import transfer_guard

    guard = transfer_guard(1024)
    guard({"filename": "video", "downloaded_bytes": 900})
    with pytest.raises(ValueError):
        guard({"filename": "audio", "downloaded_bytes": 125})


def test_direct_download_fixture(lecture, monkeypatch):
    from test_api_slides import create_mini_video

    from app.services.providers.base import VideoMetadata

    client, _ = lecture
    monkeypatch.setattr(DirectUrlProvider, "_validate_ssrf_safety", lambda self, url: ("8.8.8.8", 443))

    def download(self, url, path, progress_callback=None):
        create_mini_video(str(path))
        return VideoMetadata(title="Direct test")

    monkeypatch.setattr(DirectUrlProvider, "download", download)
    response = client.post("/api/videos/process-url", json={"url": "https://example.org/video.mp4"})
    from app.jobs import run_next

    assert response.json()["status"] == "queued"
    assert run_next()
    base = "/api/videos/" + response.json()["id"]
    assert client.get(base).json()["title"] == "Direct test"
    ticket = client.post(base + "/media-ticket").json()["token"]
    assert (
        client.get(base + "/media", params={"token": ticket}, headers={"Range": "bytes=0-100"}).status_code == 206
    )
    assert client.get(base + "/slides/status").json()["status"] == "completed"
    assert client.get(base + "/slides/export.zip").content.startswith(b"PK")


def test_resume_interrupted_jobs(lecture, monkeypatch):
    from app import main
    from app.models import Video

    _client, base = lecture
    vid, jid = base.split("/")[-1], str(uuid.uuid4())
    calls = []
    with SessionLocal() as db:
        video = db.get(Video, vid)
        video.status = "processing"
        db.add(SlideExtractionJob(id=jid, video_id=vid, user_id=video.user_id, status="pending"))
        db.commit()
    monkeypatch.setattr(main, "process_jobs", lambda *args, **kwargs: calls.append(args))
    main.resume_jobs()
    assert not calls  # cold start reconciles records, not media
    from app.jobs import run_next
    assert run_next()
    assert (vid, jid, True) in calls
    with SessionLocal() as db:
        db.get(Video, vid).status = "ready"
        db.get(SlideExtractionJob, jid).status = "cancelled"
        db.commit()
