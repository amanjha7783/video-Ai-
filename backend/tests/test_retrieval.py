from types import SimpleNamespace

from app.database import SessionLocal
from app.models import Video
from app.services import rag


def test_rank_fusion_and_multilingual_terms():
    assert rag.fuse([[0, 1], [2, 1]]).most_common(1)[0][0] == 1
    assert rag.bm25("गणित", ["physics", "गणित"])[1] > 0
    assert rag.bm25("代数", ["代数学", "言語"])[0] > 0
    assert "gradient" in rag.followup_query(
        "Give an easier example", [SimpleNamespace(role="user", content="gradient descent")]
    )


def test_timestamp_ocr_and_missing_evidence(lecture):
    client, base = lecture

    def ask(question):
        return client.post(base + "/chat", json={"question": question}).json()

    source = ask("What happened at 00:33?")["sources"][0]
    assert source["start"] == 32 and source["seek"] == 33 and source["board_time"] == 35
    assert ask("What happened at 15:30?")["sources"] == []
    assert ask("unrelated axolotls")["sources"] == []
    assert any(item["source"] == "board" for item in ask("equations on board")["sources"])
    assert len(client.get(base + "/chat-history").json()) == 8


def test_vector_ranking_and_per_video_isolation(lecture, monkeypatch):
    _client, base = lecture
    vid = base.split("/")[-1]

    def encode(values):
        return [[1.0, 0.0] if v in ("नमस्ते", "hello world") else [0.0, 1.0] for v in values]

    monkeypatch.setattr(rag, "embed_texts", encode)
    with SessionLocal() as db:
        video = db.get(Video, vid)
        rag.index_video(db, video, [{"text": "hello world", "start": 10, "end": 12}])
        db.commit()
        assert rag.retrieve(db, vid, "नमस्ते")[0]["text"] == "hello world"
        assert rag.retrieve(db, "other-video", "नमस्ते") == []


def test_invalid_citation_rejected(lecture, monkeypatch):
    from app import main

    client, base = lecture
    monkeypatch.setattr(main.settings, "llm_base_url", "http://test.invalid")
    monkeypatch.setattr(main, "generate", lambda *a, **k: "Not real [Source 99]")
    res = client.post(base + "/chat", json={"question": "गणित"}).json()
    assert res["sources"] == [] and "99" not in res["answer"]


def test_show_unreadable_board_without_claiming_to_read_it(lecture):
    from app.models import Slide

    client, base = lecture
    with SessionLocal() as db:
        db.query(Slide).filter_by(video_id=base.split("/")[-1]).update({"ocr_text": ""})
        db.commit()
    data = client.post(base + "/chat", json={"question": "Show the board at 00:35"}).json()
    assert data["sources"][0]["source"] == "image"
    assert data["sources"][0]["board_time"] == 35
    assert "could not read" in data["answer"]
