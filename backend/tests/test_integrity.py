import hashlib
import io
import os
import uuid

import pytest
from fastapi import UploadFile
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError

from app import main, storage
from app.database import SessionLocal
from app.models import LocalCleanup, Slide, User, Video
from app.services.slide_pipeline import SLIDES_DIR


def test_anonymous_upload_rejected_before_form_parsing(lecture, monkeypatch):
    from starlette.requests import Request

    client, base = lecture
    ticket = client.post(base + "/media-ticket").json()["token"]

    async def forbidden(*args, **kwargs):
        pytest.fail("request body read before authenticating")

    monkeypatch.setattr(Request, "form", forbidden)
    for token in ("", "Bearer " + ticket):
        for prefix in ("/api", "/api/v1"):
            response = client.post(prefix + "/videos/upload", files={"file": ("test.mp4", b"x")},
                                   headers={"Authorization": token, "Origin": "http://localhost:5173"})
            assert response.status_code == 401
            assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_versioned_api_matches_legacy_and_documents_private_fields(lecture):
    client, base = lecture
    versioned = base.replace("/api/", "/api/v1/")
    response = client.get(versioned)
    assert response.is_success and response.json() == client.get(base).json()
    assert "no-store" in response.headers["cache-control"]
    assert client.get(versioned, headers={"Authorization": ""}).status_code == 401
    spec = client.get("/openapi.json").raise_for_status().json()
    assert "/api/v1/videos/upload" in spec["paths"]
    schema = spec["components"]["schemas"]["VideoResponse"]["properties"]
    assert "media_filename" not in schema and "content_sha256" not in schema


def test_successful_login_upgrades_legacy_hash(lecture):
    client, _ = lecture
    uid = str(uuid.uuid4())
    password, salt = os.urandom(20).hex(), os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    original = f"pbkdf2_sha256$310000${salt.hex()}${digest.hex()}"
    email = uid + "@example.org"
    with SessionLocal.begin() as db:
        db.add(User(id=uid, email=email, password_hash=original))
    for secret, status in [(password + "x", 401), (password, 200), (password, 200)]:
        assert client.post("/api/auth/login", json={"email": email, "password": secret}).status_code == status
        with SessionLocal() as db:
            current = db.get(User, uid).password_hash
            assert current == original if status == 401 else current.startswith("pbkdf2_sha256$600000$")


@pytest.mark.parametrize("when", ["before_commit", "after_commit"])
def test_upload_commit_uncertainty(lecture, when):
    client, _ = lecture
    owner = client.get("/api/auth/me").json()["id"]
    contents = b"\x00\x00\x00\x18ftypisom" + os.urandom(20)
    before = set(main.UPLOADS_DIR.glob("*.mp4"))
    with SessionLocal() as db:
        @event.listens_for(db, when)
        def disconnect(session):
            raise SQLAlchemyError("Interrupted transaction")

        with pytest.raises(SQLAlchemyError):
            main._store_upload(UploadFile(io.BytesIO(contents), filename="clip.mp4"), db.get(User, owner), db)
    with SessionLocal() as db:
        record = db.query(Video).filter_by(user_id=owner, content_sha256=hashlib.sha256(contents).hexdigest()).first()
        if when == "before_commit":
            assert not record and before == set(main.UPLOADS_DIR.glob("*.mp4"))
        else:
            assert (main.UPLOADS_DIR / record.media_filename).read_bytes() == contents
            assert client.delete("/api/videos/" + record.id).is_success


@pytest.mark.parametrize("gallery_only", [False, True])
def test_local_cleanup_survives_interrupted_delete(lecture, monkeypatch, gallery_only):
    client, base = lecture
    vid = base.split("/")[-1]
    gallery = SLIDES_DIR / client.get("/api/auth/me").json()["id"] / vid
    with monkeypatch.context() as patch:
        def disk_busy(*args, **kwargs):
            raise PermissionError("File is open")

        patch.setattr(storage.shutil, "rmtree", disk_busy)
        assert client.delete(base + ("/slides" if gallery_only else "")).is_success
    assert gallery.exists()
    assert client.get(base).status_code == (200 if gallery_only else 404)
    if gallery_only:
        assert client.post(base + "/slides/extract").status_code == 409
    with SessionLocal.begin() as db:
        row = db.get(LocalCleanup, vid)
        assert row.attempts == 1
        row.due = 0
    assert storage.clean_local(vid)
    assert not gallery.exists() and not storage.clean_local(vid)


def test_stored_paths_cannot_escape_owner_scope(lecture):
    client, base = lecture
    with SessionLocal.begin() as db:
        slide = db.query(Slide).filter_by(video_id=base.split("/")[-1]).first()
        sid = slide.id
        slide.image_filename = "../elsewhere.jpg"
    for url in [f"/slides/{sid}/image", "/slides/export.pdf"]:
        assert client.get(base + url).status_code == 503
