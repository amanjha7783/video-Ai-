import io
import zipfile

import cv2
import numpy as np
import pytest
from pypdf import PdfReader

from app.database import SessionLocal
from app.models import Slide
from app.services.slide_dedup import unique_pdf_slides
from app.services.slide_export import generate_slide_pdf, generate_slide_zip
from app.services.slide_pipeline import get_video_slides_dir


def capture(value=2, *, movement=0, camera=True, flipped=False):
    frame = np.full((576, 1024, 3), 250, dtype=np.uint8)
    cv2.putText(frame, "Pair counting", (220, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (25, 25, 25), 3)
    cv2.putText(frame, f"x = {value}", (220, 160), cv2.FONT_HERSHEY_SIMPLEX, 1, (20, 20, 20), 2)
    if camera:
        # A textured presenter window with a moving foreground and a seam
        # that partly blends into the slide background.
        panel = frame[-144:, -192:]
        panel[:] = np.linspace(50, 197, 192, dtype=np.uint8)[None, :, None]
        panel[:4, :68] = 250
        cv2.circle(panel, (80 + movement, 80), 36, (26, 38, 45), -1)
    cv2.circle(frame, (470 + movement, 237), 3, (110, 110, 110), -1)
    return cv2.flip(frame, -1) if flipped else frame


def write_slides(folder, frames):
    slides = []
    for i, frame in enumerate(frames):
        filename = f"{i}.jpg"
        assert cv2.imwrite(str(folder / filename), frame)
        slides.append({"image_filename": filename, "timestamp_formatted": f"00:00:{i:02}"})
    return slides


@pytest.mark.parametrize("flipped", [False, True])
def test_camera_motion_and_later_return_skip_only_repeated_pages(tmp_path, flipped):
    first = capture(flipped=flipped)
    moved = capture(movement=36, flipped=flipped)
    edited = capture(3, movement=36, flipped=flipped)
    slides = write_slides(tmp_path, [first, moved, edited, moved, first])
    output = tmp_path / "slides.pdf"
    generate_slide_pdf(slides, str(tmp_path), output)
    pdf = PdfReader(output)
    assert len(pdf.pages) == 2
    for i, source in enumerate([0, 2]):
        footer = pdf.pages[i].extract_text()
        assert f"Slide {i + 1} of 2" in footer
        assert slides[source]["timestamp_formatted"] in footer
        assert pdf.pages[i].images[0].data == (tmp_path / f"{source}.jpg").read_bytes()
    archive = tmp_path / "slides.zip"
    generate_slide_zip(slides, str(tmp_path), archive)
    with zipfile.ZipFile(archive) as zf:
        assert len(zf.namelist()) == len(slides)


def test_corner_writing_and_thin_annotations_survive(tmp_path):
    first = capture(camera=False)
    cursor = capture(camera=False, movement=50)
    corner = cursor.copy()
    cv2.putText(corner, "y = 8", (865, 515), cv2.FONT_HERSHEY_SIMPLEX, 1, (20, 20, 20), 2)
    underline = corner.copy()
    cv2.line(underline, (864, 535), (939, 535), (0, 0, 190), 2)
    slides = write_slides(tmp_path, [first, cursor, corner, underline])
    assert unique_pdf_slides(slides, tmp_path) == [slides[0], slides[2], slides[3]]


def test_existing_gallery_export_respects_selection_and_keeps_originals(lecture):
    client, base = lecture
    with SessionLocal() as db:
        rows = db.query(Slide).filter_by(video_id=base.split("/")[-1]).order_by(Slide.slide_index).all()
        folder = get_video_slides_dir(rows[0].user_id, rows[0].video_id)
        write_slides(folder, [capture(), capture(movement=28), capture(3)])
        first = rows[0].id
    result = client.get(base + "/slides/export.pdf")
    result.raise_for_status()
    pdf = PdfReader(io.BytesIO(result.content))
    assert len(pdf.pages) == 2 and "00:00:05" in pdf.pages[0].extract_text()
    client.patch(base + f"/slides/{first}", json={"included": False}).raise_for_status()
    updated = PdfReader(io.BytesIO(client.get(base + "/slides/export.pdf").content))
    assert len(updated.pages) == 2 and "00:00:35" in updated.pages[0].extract_text()
    assert len(client.get(base + "/slides").json()["slides"]) == 3


def test_quick_and_full_notes_keep_both_speech_passages_on_one_board(lecture, monkeypatch):
    from app.services import notes

    client, base = lecture
    with SessionLocal() as db:
        rows = db.query(Slide).filter_by(video_id=base.split("/")[-1]).order_by(Slide.slide_index).all()
        folder = get_video_slides_dir(rows[0].user_id, rows[0].video_id)
        write_slides(folder, [capture(), capture(movement=28), capture(3)])
    # Simulate a pre-upgrade saved lecture with three separate sections.
    with monkeypatch.context() as patch:
        patch.setattr(notes, "_matches", lambda folder, files: [0, 1, 2])
        previous = client.post(base + "/notes", json={"mode": "excerpts"}).json()
        assert len(previous["sections"]) == 3
    clean = client.get(base + "/notes").json()
    assert len(clean["sections"]) == 2
    assert "3.14" in clean["sections"][0]["explanation"]
    assert "solve x = 1" in clean["sections"][0]["explanation"]
    quick = client.get(base + "/notes/quick.pdf")
    assert quick.status_code == 200
    pages = PdfReader(io.BytesIO(quick.content)).pages
    assert len(pages) == 2 and sum(len(page.images) for page in pages) == 2
    assert "solve x = 1" in pages[0].extract_text()
    assert client.get(base + "/notes").json() == clean
    regenerated = client.post(base + "/notes", json={"mode": "excerpts"}).json()
    assert len(regenerated["sections"]) == 2
    assert "3.14" in regenerated["sections"][0]["explanation"]
    assert "solve x = 1" in regenerated["sections"][0]["explanation"]
    full = client.get(base + "/export?kind=notes&fmt=pdf")
    assert sum(len(p.images) for p in PdfReader(io.BytesIO(full.content)).pages) == 2
