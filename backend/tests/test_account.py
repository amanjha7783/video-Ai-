import json
import uuid
from datetime import UTC, datetime, timedelta

from app.account import retention
from app.core.config import settings
from app.database import SessionLocal
from app.models import User, Video
from app.security import create_access_token


def test_export_is_scoped_and_excludes_auth(lecture):
    client, base = lecture
    uid = str(uuid.uuid4())
    with SessionLocal.begin() as db:
        db.add(User(id=uid, email=uid + "@example.org", password_hash="not-for-export"))
        db.add(Video(id=uid, user_id=uid, source_type="direct", title="Private other",
                     source_url="https://example.org/test.mp4?signature=secret"))
    data = client.get("/api/account/export")
    assert data.status_code == 200 and "no-store" in data.headers["cache-control"]
    records = [json.loads(line) for line in data.text.splitlines()]
    assert sum(r["type"] == "transcript_segments" for r in records) == 2
    assert sum(r["type"] == "slides" for r in records) == 3
    assert uid not in data.text and "password" not in data.text
    guest = client.get("/api/account/export", headers={"Authorization": "Bearer " + create_access_token(uid)})
    assert "Private other" in guest.text and "signature" not in guest.text and "not-for-export" not in guest.text
    assert base.split("/")[-1] not in guest.text


def test_retention_dry_run_disabled_and_active_guard(lecture, monkeypatch):
    client, base = lecture
    with SessionLocal.begin() as db:
        db.get(Video, base.split("/")[-1]).created_at = datetime.now(UTC) - timedelta(days=365)
    monkeypatch.setattr(settings, "retention_days", 0)
    assert not retention(apply=True)["enabled"]
    monkeypatch.setattr(settings, "retention_days", 90)
    assert retention() == {"enabled": True, "eligible": 1, "removed": 0}
    assert client.post(base + "/slides/extract").is_success
    assert not retention(apply=True)["removed"]
    assert client.delete(base + "/slides").status_code == 409
    assert client.post(base + "/slides/cancel").is_success
    assert retention(apply=True)["removed"] == 1
    assert client.get(base).status_code == 404
