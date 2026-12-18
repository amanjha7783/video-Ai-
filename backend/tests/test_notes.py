import io
import uuid

import pytest
from docx import Document
from pypdf import PdfReader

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
    for path in [
        "/notes",
        "/notes/quick.pdf",
        "/slides/export.pdf",
        f"/slides/{sid}/image",
        "/chat-history",
        "/transcript",
    ]:
        assert client.get(base + path).status_code == 404
    assert client.patch(base + f"/slides/{sid}", json={"included": False}).status_code == 404


def test_quick_notes_with_speech_only_and_no_model_calls(lecture, monkeypatch):
    from app.models import TranscriptSegment
    from app.services import notes

    client, base = lecture
    monkeypatch.setattr(notes, "generate", lambda *a, **kw: pytest.fail("Unexpected model request"))
    for slide in client.get(base + "/slides").json()["slides"]:
        client.patch(base + f"/slides/{slide['id']}", json={"included": False}).raise_for_status()
    response = client.get(base + "/notes/quick.pdf")
    assert response.headers["content-type"] == "application/pdf"
    page = PdfReader(io.BytesIO(response.content)).pages[0]
    assert not page.images
    assert "Transcript excerpts" in page.extract_text() and "00:00:02" in page.extract_text()
    assert client.get(base + "/notes").status_code == 404
    with SessionLocal() as db:
        db.query(TranscriptSegment).filter_by(video_id=base.split("/")[-1]).delete()
        db.commit()
    assert client.get(base + "/notes/quick.pdf").status_code == 409


def test_quick_notes_recover_only_hash_matching_upload_frames(lecture, monkeypatch, tmp_path):
    import hashlib

    from app.models import Slide, TranscriptSegment, Video
    from app.services import quick_notes
    from app.services.slide_pipeline import get_video_slides_dir

    client, base = lecture
    monkeypatch.setattr(quick_notes, "UPLOADS_DIR", tmp_path)
    (tmp_path / "lecture.mp4").touch()
    with SessionLocal() as db:
        video = db.get(Video, base.split("/")[-1])
        video.media_filename = "lecture.mp4"
        folder = get_video_slides_dir(video.user_id, video.id)
        images = []
        for row in db.query(Slide).filter_by(video_id=video.id).order_by(Slide.slide_index):
            path = folder / row.image_filename
            images.append(path.read_bytes())
            row.content_hash = hashlib.sha256(images[-1]).hexdigest()
            row.image_filename = f"missing-{row.id}.jpg"
        db.query(TranscriptSegment).filter_by(video_id=video.id).delete()
        db.commit()

    def samples(*args):
        yield 1, 5.0, images[0]
        yield 2, 35.0, images[0]  # Wrong hash, no substitution.

    monkeypatch.setattr(quick_notes.SlideExtractor, "samples", samples)
    response = client.get(base + "/notes/quick.pdf")
    pages = PdfReader(io.BytesIO(response.content)).pages
    assert len(pages) == 1 and pages[0].images[0].data == images[0]
    assert "Transcript excerpts" not in pages[0].extract_text()
    assert not list(folder.glob("missing-*.jpg"))


def test_model_sections_preserve_evidence_and_regenerate_one(lecture, monkeypatch):
    from app.core.config import settings
    from app.services import notes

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
