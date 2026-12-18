import json

from app import main
from app.database import SessionLocal
from app.models import GenerationDraft, TranscriptSegment
from app.services import local_llm


def test_remote_quota_uses_only_opted_in_cpu_fallback(monkeypatch):
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException

    from app.services import llm

    calls = []
    def exhausted(**kwargs):
        calls.append(kwargs)
        error = RuntimeError("provider details")
        error.status_code = 429
        raise error

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=exhausted)))
    monkeypatch.setattr(llm, "get_client", lambda: client)
    monkeypatch.setattr(llm.settings, "llm_base_url", "https://example.invalid")
    monkeypatch.setattr(local_llm, "available", lambda: True)
    monkeypatch.setattr(local_llm, "complete", lambda *a, **kw: "offline")
    with pytest.raises(HTTPException) as error:
        llm.generate("instructions", "evidence")
    assert error.value.status_code == 503 and "provider details" not in error.value.detail
    monkeypatch.setattr(llm.settings, "llm_cpu_fallback", True)
    assert llm.generate("instructions", "evidence") == "offline"
    assert len(calls) == 2


def test_endpoint_precedence_and_source_only_mode(lecture, monkeypatch):
    client, _ = lecture
    assert client.get("/api/health").json()["llm_provider"] == "excerpts"
    monkeypatch.setattr(local_llm, "available", lambda: True)
    assert client.get("/api/health").json()["llm_provider"] == "local"
    monkeypatch.setattr(main.settings, "llm_base_url", "http://test.invalid")
    assert client.get("/api/health").json()["llm_provider"] == "remote"


def test_hinglish_captions_resume_and_export(lecture, monkeypatch):
    client, base = lecture
    vid = base.rsplit("/", 1)[-1]
    with SessionLocal() as db:
        for i in range(2, 10):
            db.add(TranscriptSegment(video_id=vid, segment_index=i, start=40 + i, end=41 + i, text="गति"))
        db.commit()
    calls = []
    monkeypatch.setattr(local_llm, "available", lambda: True)

    def complete(system, text, temp, schema, *, roman):
        assert roman
        assert "Hinglish" in system and "Roman" in system
        batch = json.loads(text)
        calls.append(len(batch))
        assert schema["required"] == list(batch)
        return json.dumps({k: "Speed ko samjho." for k in reversed(batch)})

    monkeypatch.setattr(local_llm, "complete", complete)
    body = {"language": "hinglish", "incremental": True}
    first = client.post(base + "/translate", json=body).json()
    assert first["completed"] == 8 and first["total"] == 10
    assert client.get(base + "/translations").json() == []
    data = client.post(base + "/translate", json=body).json()
    assert data["done"] and calls == [8, 2]
    assert data["segments"][0]["text"] == "Speed ko samjho."
    assert data["segments"][0]["start"] == 2
    assert "हिन्दी" in client.get(base + "/transcript").text
    assert "00:00:02,000" in client.get(base + "/subtitles/hinglish").text
    assert "Speed ko samjho" in client.get(base + "/subtitles/hinglish?fmt=vtt").text
    with SessionLocal() as db:
        assert not db.query(GenerationDraft).filter_by(video_id=vid).count()


def test_notes_resume_uses_requested_language(lecture, monkeypatch):
    client, base = lecture
    monkeypatch.setattr(local_llm, "available", lambda: True)
    calls = []

    def complete(system, text, temp, schema, *, roman):
        assert roman
        assert "Hinglish" in system and "Roman" in system
        calls.append(text)
        if schema:
            return '{"title":"Equation","explanation":"x ki value ek hai.","takeaway":"x = 1"}'
        return "Equation mein x ko samjho."

    monkeypatch.setattr(local_llm, "complete", complete)
    body = {"language": "hinglish", "incremental": True}
    assert client.post(base + "/notes", json=body).json()["completed"] == 1
    assert client.get(base + "/notes?language=hinglish").status_code == 404
    result = client.post(base + "/notes", json=body).json()
    assert len(calls) == 3
    assert len(result["sections"]) == 2
    assert result["sections"][0]["board"]["ocr"] == "x = 0"
    assert client.get(base + "/export?kind=notes&fmt=pdf&language=hinglish").content.startswith(b"%PDF")


def test_hinglish_in_explanation_prompts(lecture, monkeypatch):
    client, base = lecture
    monkeypatch.setattr(main.settings, "llm_base_url", "http://test.invalid")
    calls = []

    def generate(system, text, **kwargs):
        assert "Hinglish" in system + text and "Roman" in system + text
        calls.append(system)
        if "chaptering" in system:
            return '[{"title":"Equation","summary":"x ki value","start":2,"end":14}]'
        return "Is example mein x ki value 1 hai. [Source 1]"

    monkeypatch.setattr(main, "generate", generate)
    for endpoint, body in [
        ("chat", {"question": "Explain x = 1"}),
        ("study", {"kind": "topics"}),
        ("summarize", {}),
    ]:
        res = client.post(base + "/" + endpoint, json={"language": "hinglish", **body})
        assert res.status_code == 200 and "x ki value" in res.text
    assert client.post(base + "/chapters?language=hinglish").status_code == 200
    assert len(calls) == 4


def test_checkpoints_restart_when_caption_changes(lecture, monkeypatch):
    client, base = lecture
    vid = base.rsplit("/", 1)[-1]
    with SessionLocal() as db:
        for index in range(2, 17):
            db.add(
                TranscriptSegment(video_id=vid, segment_index=index, start=index + 40, end=index + 41, text="गति")
            )
        db.commit()

    monkeypatch.setattr(local_llm, "available", lambda: True)
    first_texts = []

    def complete(system, text, temp, schema, *, roman):
        assert roman and "English" in system
        first_texts.append(json.loads(text)[0])
        return json.dumps(["Speed"] * schema["minItems"])

    monkeypatch.setattr(local_llm, "complete", complete)
    body = {"language": "en", "incremental": True}
    assert client.post(base + "/translate", json=body).json()["completed"] == 16
    with SessionLocal() as db:
        db.query(TranscriptSegment).filter_by(video_id=vid, segment_index=0).update({"text": "Updated"})
        db.commit()
    assert client.post(base + "/translate", json=body).json()["completed"] == 16
    assert len(first_texts) == 2 and first_texts[-1] == "Updated"
    assert client.get(base + "/translations").json() == []


def test_saved_notes_survive_enabling_local_model(lecture, monkeypatch):
    client, base = lecture
    vid = base.rsplit("/", 1)[-1]
    with SessionLocal() as db:
        db.query(TranscriptSegment).filter_by(video_id=vid, segment_index=0).update({"text": "content " * 700})
        db.add(TranscriptSegment(video_id=vid, segment_index=2, start=19, end=23, text="More evidence"))
        db.commit()
    original = client.post(base + "/notes", json={"mode": "excerpts"}).json()
    monkeypatch.setattr(local_llm, "available", lambda: True)
    assert client.get(base + "/notes").json() == original


def test_quiz_localizes_english_fields_without_changing_score_or_time(lecture, monkeypatch):
    client, base = lecture
    monkeypatch.setattr(local_llm, "available", lambda: True)

    def complete(system, text, temp, schema, *, roman):
        assert roman
        if schema["type"] == "array":
            assert schema["items"]["properties"]["options"]["maxItems"] == 4
            return json.dumps(
                [
                    {
                        "question": "What is the value of x?",
                        "options": ["0", "1", "2", "3"],
                        "answer": "1",
                        "explanation": "The board shows x = 1.",
                        "source": 1,
                    }
                ]
            )
        assert list(json.loads(text)) == ["c0", "c1"]
        return json.dumps({"c1": "Board par x = 1 hai.", "c0": "x ki value kya hai?"})

    monkeypatch.setattr(local_llm, "complete", complete)
    response = client.post(base + "/study", json={"kind": "mcqs", "language": "hinglish", "count": 1})
    assert response.status_code == 200
    item = response.json()["content"][0]
    assert item["question"] == "x ki value kya hai?"
    assert item["explanation"] == "Board par x = 1 hai."
    assert item["answer"] == "1" and item["options"][1] == "1"
    assert item["timestamp"] == response.json()["sources"][0]["start"]
