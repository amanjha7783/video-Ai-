"""An on-demand printable guide made from original images and caption excerpts."""

import hashlib
import io
import re
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

from app.models import Slide, SlideExtractionJob
from app.services.documents import draw, lines
from app.services.notes import lecture_groups, selected_boards
from app.services.slide_extractor import SlideExtractor, format_timestamp
from app.services.slide_pipeline import UPLOADS_DIR, get_video_slides_dir
from app.storage import asset_path


def _recover_frames(db, video, folder, scratch):
    """If gallery files disappeared, only reuse exact frames of the local upload."""
    if not video.media_filename or not video.duration:
        return {}
    source = asset_path(UPLOADS_DIR, video.media_filename)
    if not source.is_file():
        return {}
    rows = db.query(Slide).filter_by(user_id=video.user_id, video_id=video.id, included=True)
    missing = {
        round(row.timestamp_seconds, 3): row
        for row in rows
        if row.content_hash and not asset_path(folder, row.image_filename).is_file()
    }
    if not missing:
        return {}
    job = (
        db.query(SlideExtractionJob)
        .filter_by(user_id=video.user_id, video_id=video.id, status="completed")
        .order_by(SlideExtractionJob.created_at.desc())
        .first()
    )
    config = (job.settings_json or {}) if job else {}
    extractor = SlideExtractor(
        sample_fps=config.get("sample_fps", 1), output_width=config.get("output_width", 1280)
    )
    recovered = {}
    try:
        with closing(extractor.samples(str(source), video.duration)) as frames:
            for _, timestamp, jpeg in frames:
                row = missing.pop(round(timestamp, 3), None)
                if row and hashlib.sha256(jpeg).hexdigest() == row.content_hash:
                    path = scratch / f"{row.id}.jpg"
                    path.write_bytes(jpeg)
                    recovered[row.id] = str(path)
                if not missing:
                    break
    except (OSError, RuntimeError, ValueError):
        # A partial collection or a transcript can still be used offline.
        pass
    return recovered


def _passages(segments):
    """Combine adjacent caption fragments. Prefer sentence boundaries."""
    start, text = 0, ""
    for item in segments:
        for fragment in re.split(r"(?<=[.!?।。])\s+", item["text"].strip()):
            if not text:
                start = item["start"]
            text = (text + " " + fragment).strip()
            if len(text) >= 245 or (len(text) >= 95 and re.search(r"[.!?।。]$", text)):
                yield start, text
                text = ""
    if text:
        yield start, text


def _sample(items, limit):
    # An ASR caption that straddles a section boundary can leave a dangling
    # clause. Prefer substantial passages when the section has other evidence.
    longer = [item for item in items if len(item[1]) >= 60]
    if len(longer) >= 2:
        items = longer
    if len(items) <= limit:
        return items
    return [items[round(i * (len(items) - 1) / (limit - 1))] for i in range(limit)]


def _short(text, size, width):
    parts = list(lines(" ".join(text.split()), size, width - size))
    if not parts:
        return ""
    return parts[0] + ("…" if len(parts) > 1 else "")


def quick_notes_pdf(db, video):
    folder = get_video_slides_dir(video.user_id, video.id)
    with TemporaryDirectory() as scratch:
        recovered = _recover_frames(db, video, folder, Path(scratch))
        boards = selected_boards(db, video, skip_missing=True, recovered=recovered)
        groups, _, _ = lecture_groups(db, video, 3600, boards=boards)
        if not groups:
            raise HTTPException(409, "Finish transcription or extract and select a slide to make notes.")
        output = io.BytesIO()
        pdf = Canvas(output, pagesize=A4)
        pdf.setTitle(f"{video.title} · Quick notes")
        pdf.setAuthor("VideoMind AI")
        for number, group in enumerate(groups, 1):
            _page(pdf, video.title, group, folder, number, len(groups))
            pdf.showPage()
        pdf.save()
        return output.getvalue()


def _page(pdf, title, group, folder, number, total):
    ink, accent, muted = "#172638", "#364b9a", "#54657c"
    board = group["board"]
    draw(pdf, 40, 799, "VIDEOMIND   /   QUICK NOTES", 10, accent)
    draw(pdf, 212, 799, _short(title, 10, 342), 10, muted)
    pdf.setStrokeColor("#cbd4e1")
    pdf.line(40, 785, 555, 785)
    stamp = format_timestamp(group["start"])
    # The same heading can occur in several captures of one slide. Only one
    # survives, so the first OCR line is useful even if it was repeated.
    heading = group["chapter"]
    if board:
        first = (board["ocr"].strip().splitlines() or [""])[0].strip()
        if 5 <= len(first) <= 95 and sum(c.isalpha() for c in first) >= 4 and "=" not in first:
            heading = first
    heading = heading or f"Lecture section {number}"
    draw(pdf, 40, 747, _short(heading, 17, 425), 17, ink)
    draw(pdf, 491, 748, stamp, 12, accent)
    y = 724
    if board:
        path = folder / board["image_filename"]
        with Image.open(path) as img:
            scale = min(515 / img.width, 300 / img.height)
            w, h = img.width * scale, img.height * scale
        y -= h
        pdf.drawImage(str(path), (595 - w) / 2, y, w, h)
        y -= 16
        draw(pdf, 40, y, "Original slide   /   " + board["timestamp_formatted"], 9, muted)
        y -= 29
    passages = list(_passages(group["segments"]))
    if passages:
        draw(pdf, 40, y, "Transcript excerpts", 13, accent)
        y -= 23
        for start, text in _sample(passages, 4 if board else 8):
            body = list(lines(text, 10.5, 438))
            if len(body) > 4:
                body = body[:4]
                body[-1] = body[-1].rstrip() + "…"
            if y - len(body) * 15 < 100:
                break
            draw(pdf, 40, y, format_timestamp(start), 9.5, muted)
            for line in body:
                draw(pdf, 108, y, line, 10.5, ink)
                y -= 15
            y -= 11
    draw(pdf, 40, y - 7, "My notes", 12, accent)
    y -= 32
    while y >= 62:
        pdf.line(40, y, 555, y)
        y -= 24
    draw(pdf, 40, 32, "Source material   /   Check the recording for exact wording", 9, muted)
    draw(pdf, 494, 32, f"{number}  /  {total}", 10, accent)
