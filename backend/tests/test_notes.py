import io
import uuid

import pytest
from pypdf import PdfReader
from docx import Document

from app.database import SessionLocal
from app.models import User
from app.security import create_access_token
from app.services.documents import font_for, fonts


def test_notes_exports_and_selection(lecture):
    client, base = lecture
    notes = client.post(base + "/notes", json={}).json()
    assert len(notes["sections"]) == 2
    assert notes["sections"][0]["formulas"] == ["हिन्दी গণিত π = 3.14", "x = 0"]
    assert notes["sections"][1]["examples"] == ["For example solve x = 1"]
    assert client.post(base + "/notes", json={"section": 1}).json()["sections"][0] == notes["sections"][0]
    pdf = PdfReader(io.BytesIO(client.get(base + "/export?kind=notes&fmt=pdf").content))
    assert len(pdf.pages) == 5
    assert "Contents" in pdf.pages[1].extract_text()
    assert "3" in pdf.pages[1].extract_text()
    assert pdf.pages[2].images[0].image.getpixel((0, 0))[0] > 240
    assert pdf.pages[3].images[0].image.getpixel((0, 0))[2] > 240
    assert len(Document(io.BytesIO(client.get(base + "/export?kind=notes&fmt=docx").content)).inline_shapes) == 2
    assert "data:image/jpeg" in client.get(base + "/export?kind=notes&fmt=md").text
    transcript = PdfReader(io.BytesIO(client.get(base + "/export?fmt=pdf").content))
    assert "3.14" in transcript.pages[0].extract_text()
    assert "x = 1" in transcript.pages[0].extract_text()
    boards = client.get(base + "/slides").json()["slides"]
    assert len(PdfReader(io.BytesIO(client.get(base + "/slides/export.pdf").content)).pages) == 2
    client.patch(base + f"/slides/{boards[1]['id']}", json={"included": False}).raise_for_status()
    assert client.get(base + "/notes").status_code == 404
    assert len(PdfReader(io.BytesIO(client.get(base + "/slides/export.pdf").content)).pages) == 1
    assert client.post(base + "/notes", json={"language": "ja"}).status_code == 503


def test_fonts_for_indic_text():
    for ch in "हক":
        if any(ord(ch) in f.face.charWidths for f in fonts()):
            assert any(f.fontName == font_for(ch) and ord(ch) in f.face.charWidths for f in fonts())
        else:
            pytest.skip("Install Devanagari and Bengali TTFs to verify glyph coverage")


def test_private_notes(lecture):
    client, base = lecture
    sid = client.get(base + "/slides").json()["slides"][0]["id"]
    with SessionLocal() as db:
        uid = str(uuid.uuid4())
        db.add(User(id=uid, email=f"{uid}@example.org", password_hash="unused"))
        db.commit()
        client.headers["Authorization"] = "Bearer " + create_access_token(uid)
    for path in ["/notes", "/slides/export.pdf", f"/slides/{sid}/image", "/chat-history", "/transcript"]:
        assert client.get(base + path).status_code == 404
    assert client.patch(base + f"/slides/{sid}", json={"included": False}).status_code == 404


def test_model_sections_preserve_evidence_and_regenerate_one(lecture, monkeypatch):
    from app.services import notes
    from app.core.config import settings

    client, base = lecture
    calls = []

    def generate(system, prompt, **kwargs):
        calls.append(prompt)
        if "JSON" in system:
            return '{"title":"Algebra","explanation":"Example","takeaway":"x","quiz":["Solve x"]}'
        return "Summary"

    monkeypatch.setattr(settings, "llm_base_url", "http://test.invalid")
    monkeypatch.setattr(notes, "generate", generate)
    data = client.post(base + "/notes", json={"language": "fr", "quiz": True}).json()
    assert data["sections"][0]["board"]["ocr"] == "x = 0"
    assert data["final"]["quiz"] == ["Solve x"]
    assert len(calls) == 3
    calls.clear()
    client.post(base + "/notes", json={"language": "fr", "section": 1}).raise_for_status()
    assert len(calls) == 2 and "x = 1" in calls[0]
