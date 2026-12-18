"""ReportLab exports shared by transcripts, board footers and lecture notes."""

import base64
import io
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.pdfgen.canvas import Canvas

from app.core.config import settings
from app.services.slide_extractor import format_timestamp
from app.storage import asset_path


@lru_cache(maxsize=1)
def fonts():
    windows = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    linux = Path("/usr/share/fonts/truetype")
    paths = [Path(p) for p in settings.pdf_font_paths.split(os.pathsep) if p]
    paths += [windows / f for f in ("arial.ttf", "Nirmala.ttc", "seguisym.ttf", "YuGothR.ttc")]
    paths += [linux / "dejavu/DejaVuSans.ttf", linux / "ipafont-gothic/ipag.ttf"]
    paths += sorted((linux / "noto").glob("NotoSans*-Regular.ttf"))
    result = []
    for i, path in enumerate(paths):
        if path.is_file():
            try:
                face = TTFont(f"VM{i}", str(path), shapable=True)
                pdfmetrics.registerFont(face)
                result.append(face)
            except TTFError:
                continue
    if not result:
        face = TTFont("VMFallback", "Vera.ttf", shapable=True)
        pdfmetrics.registerFont(face)
        result.append(face)
    return result


@lru_cache(maxsize=4096)
def font_for(char):
    return next((f.fontName for f in fonts() if ord(char) in f.face.charWidths), fonts()[0].fontName)


def runs(text):
    name, buf = "", ""
    for char in text:
        chosen = font_for(char)
        if chosen != name and buf:
            yield name, buf
            buf = ""
        name = chosen
        buf += char
    if buf:
        yield name, buf


def width(text, size):
    return sum(pdfmetrics.stringWidth(part, name, size) for name, part in runs(text))


def draw(c, x, y, text, size, color="#19263e"):
    c.setFillColor(color)
    for name, part in runs(text):
        c.setFont(name, size)
        c.drawString(x, y, part, shaping=True)
        x += pdfmetrics.stringWidth(part, name, size)


def lines(text, size, limit):
    line, used = "", 0
    for word in re.findall(r"\S+\s*|\s+", text):
        amount = width(word, size)
        if line and used + amount > limit:
            yield line.rstrip()
            line, used = "", 0
        if amount > limit:
            for char in word:
                cw = width(char, size)
                if used + cw > limit:
                    yield line
                    line, used = "", 0
                line += char
                used += cw
        else:
            line += word
            used += amount
    if line.strip():
        yield line.rstrip()


class Page:
    def __init__(self, title):
        self.file = io.BytesIO()
        self.c = Canvas(self.file, pagesize=A4)
        self.c.setTitle(title)
        self.y = 785

    def advance(self):
        draw(self.c, 43, 28, "VideoMind AI", 9, "#52617b")
        draw(self.c, 529, 28, str(self.c.getPageNumber()), 9)
        self.c.showPage()
        self.y = 785

    def text(self, value, size=11, color="#19263e"):
        for para in value.splitlines():
            for line in lines(para, size, 505):
                if self.y < 46 + size:
                    self.advance()
                draw(self.c, 44, self.y, line, size, color)
                self.y -= size * 1.55
        self.y -= 6

    def finish(self):
        self.advance()
        self.c.save()
        return self.file.getvalue()


def text_pdf(title, content):
    page = Page(title)
    page.text(title, 19)
    page.text(content)
    return page.finish()


def blocks(section):
    board = section.get("board")
    if board:
        yield "Board OCR · verify against the image", board["ocr"] or "Unclear or OCR unavailable"
    for field, label in [
        ("explanation", {"excerpts": "Teacher's words", "edited": "Personal notes"}.get(section.get("mode"), "Explanation")),
        ("summary", "Lecture summary"),
        ("takeaways", "Key takeaways"),
        ("revision", "Revision notes"),
        ("definitions", "Definitions"),
        ("formulas", "Formulas · verify against the source"),
        ("examples", "Examples"),
        ("observations", "Observations"),
        ("quiz", "Practice questions"),
    ]:
        value = section.get(field)
        if value:
            yield label, value if isinstance(value, str) else "\n".join(value)


def lecture_pdf(notes, folder):
    page = Page(notes["title"])
    page.text("VIDEOMIND     /     AI LECTURE NOTES", 13, "#454fa3")
    page.y -= 96
    page.text(notes["title"], 25)
    duration = format_timestamp(notes["duration"]) if notes["duration"] else "Unknown"
    page.text(
        f"Original language   {notes['original'] or 'Unknown'}\nDuration   {duration}\n"
        f"Generated   {notes['generated']}\nNotes language   {notes['language']}",
        12,
    )
    page.advance()
    sections = notes["sections"] + [dict(title="Revision guide", **notes["final"])]
    # One contents row per section, fixed height, 24 per page. Fill page references
    # after pagination using forward references to ReportLab form objects.
    for i, section in enumerate(sections):
        if i and i % 24 == 0:
            page.advance()
        if i % 24 == 0:
            page.text("Contents", 20)
        heading = next(lines(section["title"], 10, 385), "")
        draw(page.c, 44, page.y, format_timestamp(section["start"]) if "start" in section else "", 10, "#454fa3")
        draw(page.c, 112, page.y, heading, 10)
        page.c.saveState()
        page.c.translate(524, page.y)
        page.c.doForm(f"page{i}")
        page.c.restoreState()
        page.y -= 28
    for i, section in enumerate(sections):
        page.advance()
        page.c.beginForm(f"page{i}")
        draw(page.c, 0, 0, str(page.c.getPageNumber()), 10)
        page.c.endForm()
        if "start" in section:
            page.text(
                f"{i + 1:02d}    /    {format_timestamp(section['start'])}    /    {section['mode']}",
                10,
                "#454fa3",
            )
        page.text(section["title"], 18)
        board = section.get("board")
        if board:
            path = asset_path(folder, board["image_filename"])
            with Image.open(path) as image:
                scale = min(505 / image.width, 320 / image.height)
                w, h = image.width * scale, image.height * scale
            if page.y - h < 90:
                page.advance()
            page.y -= h
            page.c.drawImage(str(path), 44, page.y, w, h)
            page.y -= 16
            page.text("Original board   " + board["timestamp_formatted"], 9, "#52617b")
        for label, value in blocks(section):
            if page.y < 105:
                page.advance()
            page.text(label, 12, "#454fa3")
            page.text(value)
    return page.finish()


def lecture_document(notes, folder, fmt):
    if fmt == "pdf":
        return lecture_pdf(notes, folder), "application/pdf"
    from docx import Document
    from docx.shared import Inches

    doc = Document() if fmt == "docx" else None
    md = []

    def add(text, level=0):
        if doc:
            if level:
                doc.add_heading(text, level)
            else:
                doc.add_paragraph(text)
        else:
            md.append(("#" * level + " " if level else "") + text)

    add(notes["title"], 1)
    add(f"{notes['generated']} · {notes['language']}")
    for section in notes["sections"] + [dict(title="Revision guide", **notes["final"])]:
        tag = format_timestamp(section["start"]) + " · " if "start" in section else ""
        add(tag + section["title"], 2)
        if board := section.get("board"):
            path = asset_path(folder, board["image_filename"])
            if doc:
                doc.add_picture(str(path), width=Inches(6))
            elif fmt == "md":
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                add(f"![Board {board['timestamp_formatted']}](data:image/jpeg;base64,{encoded})")
            add("Board at " + board["timestamp_formatted"])
        for label, value in blocks(section):
            add(label, 3)
            add(value)
    if doc:
        data = io.BytesIO()
        doc.save(data)
        return data.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return "\n\n".join(md).encode(), "text/markdown" if fmt == "md" else "text/plain"
