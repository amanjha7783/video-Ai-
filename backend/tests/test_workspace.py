from uuid import uuid4

from app import jobs, learning, main
from app.core.config import settings
from app.database import SessionLocal
from app.models import Chapter, TranscriptSegment, User, WorkerPulse
from app.security import create_access_token


def test_worker_liveness_expires_separately_from_api(lecture):
    client, _ = lecture
    assert client.get("/api/ready/worker").status_code == 503
    jobs._pulse("test-pool", True)
    assert client.get("/api/ready/worker").status_code == 200
    assert client.get("/api/ready").json()["worker_online"]
    with SessionLocal.begin() as db:
        db.get(WorkerPulse, "test-pool").seen = 1
    assert client.get("/api/ready/worker").status_code == 503
    jobs._pulse("test-pool", False)
    assert client.get("/api/ready").json()["status"] == "ready"


def test_quality_survives_other_edits_and_conflicts_are_detected(lecture, monkeypatch):
    client, base = lecture
    with SessionLocal.begin() as db:
        for line in db.query(TranscriptSegment).filter_by(video_id=base.split("/")[-1]):
            line.words, line.confidence = [{"word": "test"}], 0.75
    monkeypatch.setattr(main, "prepare_index", lambda _: [])
    old = client.get(base + "/transcript").json()
    old["segments"][1].update(text="Revised", confidence=1)
    old["segments"][0].update(words=[], confidence=0)
    assert client.put(base + "/transcript", json=old).is_success
    a, b = client.get(base + "/transcript").json()["segments"]
    assert a["confidence"] == 0.75 and a["words"] == [{"word": "test"}]
    assert b["words"] is None and b["confidence"] is None
    assert client.put(base + "/transcript", json=old).status_code == 409
    assert client.get(base + "/transcript/original").json()["segments"][1]["confidence"] == 0.75


def test_chapter_filters_timestamp_board_and_context(lecture):
    client, base = lecture
    vid = base.split("/")[-1]
    with SessionLocal.begin() as db:
        db.add(Chapter(video_id=vid, title="Intro", start=0, end=30))
        db.add(Chapter(video_id=vid, title="Example", start=30, end=50))
    assert client.post(base + "/search", json={"query": "00:33", "chapter": 1}).json()["results"] == []
    assert client.post(base + "/chat", json={"question": "example", "chapter": 9}).json()["sources"] == []
    for query in ("00:33", "board", "summary"):
        results = client.post(base + "/search", json={"query": query, "chapter": 2}).json()["results"]
        assert results and all(30 <= r["start"] < 50 for r in results)
        assert all(r.get("board_time", 35) == 35 for r in results)
        assert all(30 <= t["start"] < 50 for r in results for t in r["context"])


def test_note_edits_queued_preserve_evidence_and_export_history(lecture, monkeypatch):
    client, base = lecture
    notes = client.post(base + "/notes", json={}).json()
    payload = {"section": 0, "revision": notes["revision"], "title": "My section",
               "explanation": "x = 3", "board": {"id": 999}, "start": 3000}
    uid = str(uuid4())
    with SessionLocal.begin() as db:
        db.add(User(id=uid, email=uid + "@example.org", password_hash="unused"))
    other = {"Authorization": "Bearer " + create_access_token(uid)}
    assert client.patch(base + "/notes", json=payload, headers=other).status_code == 404
    monkeypatch.setattr(settings, "worker_mode", "external")
    client.headers["Prefer"] = "respond-async"
    result = client.patch(base + "/notes", json=payload)
    assert result.status_code == 202
    assert client.delete(base).status_code == 409
    assert learning.run_learning()
    updated = client.get(result.headers["location"]).json()
    first = updated["sections"][0]
    assert first["board"] == notes["sections"][0]["board"] and first["start"] == notes["sections"][0]["start"]
    assert first["mode"] == "edited" and updated["revision"] != notes["revision"]
    assert client.get(base + "/notes").json() == updated
    export = client.get(base + "/export?kind=notes&fmt=md")
    assert export.status_code == 202 and learning.run_learning()
    assert "My section" in client.get(export.headers["location"]).text
    stale = client.patch(base + "/notes", json=payload)
    assert learning.run_learning()
    assert client.get(stale.headers["location"]).status_code == 409
    assert client.delete(base + "/slides").is_success
    assert "My section" in client.get("/api/account/export").text
    assert "My section" not in client.get("/api/account/export", headers=other).text
