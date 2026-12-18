"""Exercise the actual queue, not the manual-mode handler shortcut."""
import time
import uuid

import pytest

from app import learning, main
from app.core.config import settings
from app.database import SessionLocal
from app.models import LearningTask, User
from app.security import create_access_token


@pytest.fixture
def queued(lecture, monkeypatch):
    client, base = lecture
    monkeypatch.setattr(settings, "worker_mode", "external")
    client.headers["Prefer"] = "respond-async"
    yield client, base
    with SessionLocal.begin() as db:
        db.query(LearningTask).filter_by(video_id=base.split("/")[-1]).delete()


def test_async_chat_owner_dedup_and_commit(queued):
    client, base = queued
    payload = {"question": "What happened at 00:33?"}
    first = client.post(base + "/chat", json=payload)
    assert first.status_code == 202
    url = first.headers["location"]
    assert client.post(base + "/chat", json=payload).headers["location"] == url
    uid = str(uuid.uuid4())
    with SessionLocal.begin() as db:
        db.add(User(id=uid, email=uid + "@example.org", password_hash="unused"))
    other = {"Authorization": "Bearer " + create_access_token(uid)}
    assert client.post(base + "/chat", json=payload, headers=other).status_code == 404
    assert client.get(url, headers=other).status_code == 404
    assert client.get(base + "/chat-history").json() == []
    assert learning.run_learning()
    assert not learning.run_learning()
    assert client.get(url).json()["sources"][0]["seek"] == 33
    assert len(client.get(base + "/chat-history").json()) == 2
    assert client.get(url, headers=other).status_code == 404
    with SessionLocal() as db:
        task = db.get(LearningTask, first.json()["task_id"])
        assert task.arguments == {} and task.active_key is None


def test_async_notes_pdf_result_and_cleanup(queued):
    client, base = queued
    res = client.get(base + "/notes/quick.pdf")
    assert res.status_code == 202
    assert learning.run_learning()
    url = res.headers["location"]
    pdf = client.get(url)
    assert pdf.content.startswith(b"%PDF") and "no-store" in pdf.headers["cache-control"]
    with SessionLocal.begin() as db:
        task = db.get(LearningTask, res.json()["task_id"])
        assert task.result == {"format": "pdf", "bytes": len(pdf.content)}
        path = learning._pdf_path(task)
        task.expires = 0
    learning.expire_tasks()
    assert not path.exists()
    assert client.get(url).status_code == 404


@pytest.mark.parametrize(("route", "suffix", "magic"), [
    ("/slides/export.pdf", "pdf", b"%PDF"),
    ("/export?fmt=pdf", "pdf", b"%PDF"),
    ("/export?kind=notes&fmt=docx", "docx", b"PK"),
    ("/export?kind=notes&fmt=md", "md", b"# "),
])
def test_worker_documents_are_private_and_expire(queued, route, suffix, magic):
    client, base = queued
    if "kind=notes" in route:
        assert client.post(base + "/notes", json={}).status_code == 202
        assert learning.run_learning()
    res = client.get(base + route)
    assert res.status_code == 202
    with SessionLocal() as db:
        task = db.get(LearningTask, res.json()["task_id"])
        assert not ({"token", "bearer", "user"} & task.arguments.keys())
        path = learning._export_path(task, suffix)
    assert learning.run_learning()
    data = client.get(res.headers["location"])
    assert data.content.startswith(magic) and data.content == path.read_bytes()
    assert ("." + suffix) in data.headers["content-disposition"]
    with SessionLocal.begin() as db:
        db.get(LearningTask, res.json()["task_id"]).expires = 0
    learning.expire_tasks()
    assert not path.exists()


def test_zip_built_by_worker_survives_ticket_expiry(queued):
    client, base = queued
    response = client.get(base + "/slides/export.zip")
    assert response.status_code == 202 and learning.run_learning()
    download = client.get(response.headers["location"])
    assert download.content.startswith(b"PK")
    with SessionLocal.begin() as db:
        task = db.get(LearningTask, response.json()["task_id"])
        assert task.result["archive"] == "slides.zip" and "token" not in task.arguments
        path = learning.SLIDES_DIR / task.user_id / task.video_id / task.result["archive"]
        task.expires = 0
    learning.expire_tasks()
    assert path.read_bytes() == download.content
    assert client.get(response.headers["location"]).status_code == 404


def test_recovery_does_not_replay_paid_calls_or_publish_lost_work(queued, monkeypatch):
    client, base = queued
    monkeypatch.setattr(main, "provider", lambda: "remote")
    calls = []
    def interrupted(*args, **kwargs):
        calls.append(1)
        with SessionLocal.begin() as db:
            db.get(LearningTask, task_id).lease_until = int(time.time()) - 1
        return "This must never be committed."
    monkeypatch.setattr(main, "generate", interrupted)
    res = client.post(base + "/summarize", json={})
    task_id = res.json()["task_id"]
    assert learning.run_learning()
    learning.expire_tasks()
    assert client.get(res.headers["location"]).status_code == 503
    assert client.get(base + "/export?kind=summary").status_code == 404
    assert not learning.run_learning()
    assert calls == [1]


def test_failed_task_releases_quota_and_hides_internal_error(queued, monkeypatch):
    client, base = queued
    monkeypatch.setattr(settings, "max_active_jobs_per_user", 1)
    def unavailable(*args, **kwargs):
        raise RuntimeError("sensitive fixture")
    monkeypatch.setattr(main, "retrieve", unavailable)
    first = client.post(base + "/search", json={"query": "algebra"})
    assert client.post(base + "/search", json={"query": "other"}).status_code == 429
    assert learning.run_learning()
    result = client.get(first.headers["location"])
    assert result.status_code == 503 and "sensitive" not in result.text
    assert client.post(base + "/search", json={"query": "other"}).status_code == 202


def test_async_transcript_edit_preserves_source_and_reindexes(queued, monkeypatch):
    client, base = queued
    original = client.get(base + "/transcript").json()["segments"]
    edited = [dict(original[0], text="corrected caption", confidence=1.0), original[1]]
    monkeypatch.setattr(main, "prepare_index", lambda s: [])
    response = client.put(base + "/transcript", json={"segments": edited})
    assert response.status_code == 202 and learning.run_learning()
    assert client.get(response.headers["location"]).json()["rag_status"] == "indexing_failed"
    assert client.get(base + "/transcript/original").json()["segments"][0]["text"] == original[0]["text"]
    saved = client.get(base + "/transcript").json()["segments"]
    assert saved[0]["text"] == "corrected caption" and saved[0]["confidence"] is None
    search = client.post(base + "/search", json={"query": "corrected"})
    assert learning.run_learning()
    assert "corrected" in client.get(search.headers["location"]).json()["results"][0]["text"]
