"""Compare board regions. The output always points at an unmodified sampled JPEG."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np

from app.core.config import settings

log = logging.getLogger(__name__)
SIZE = (512, 288)


def board_transform(gray):
    """Lock onto a large rectangular rim. Fall back to the whole frame."""
    contours, _ = cv2.findContours(cv2.Canny(gray, 45, 135), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:6]:
        if cv2.contourArea(contour) < gray.size * 0.5:
            break
        poly = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
        if len(poly) != 4 or not cv2.isContourConvex(poly):
            continue
        pts = poly.reshape(4, 2).astype(np.float32)
        x, y = pts.T
        order = [np.argmin(x + y), np.argmax(x - y), np.argmax(x + y), np.argmin(x - y)]
        if len(set(order)) == 4:
            w, h = SIZE
            return cv2.getPerspectiveTransform(pts[order], np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
    return None


def ssim(a, b):
    """Local structural similarity, averaged over Gaussian windows."""
    x, y = (cv2.resize(i, (192, 108), interpolation=cv2.INTER_AREA).astype(np.float32) for i in (a, b))

    def mean(img):
        return cv2.GaussianBlur(img, (7, 7), 1.5)

    u, v = mean(x), mean(y)
    cov = mean(x * y) - u * v
    variance = mean(x * x) - u * u + mean(y * y) - v * v
    return float(
        np.mean(((2 * u * v + 6.5025) * (2 * cov + 58.5225)) / ((u * u + v * v + 6.5025) * (variance + 58.5225)))
    )


class BoardReader:
    """One OCR engine per extraction, never shared across jobs or threads."""

    def __init__(self):
        self.api = None
        self.results = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.api is not None:
            self.api.End()
            self.api = None
        self.results.clear()

    def __call__(self, jpeg: bytes) -> str:
        if settings.ocr_backend == "off":
            return ""
        key = hashlib.sha256(jpeg).digest()
        if key not in self.results:
            if len(self.results) >= 64:
                self.results.pop(next(iter(self.results)))
            if settings.ocr_backend == "tesserocr" or not shutil.which(settings.tesseract_cmd):
                self.results[key] = self._native(jpeg)
            else:
                self.results[key] = _cli(jpeg)
        return self.results[key]

    def _native(self, jpeg):
        folder = Path(settings.tessdata_dir or Path(sys.prefix) / "tessdata")
        if not folder.is_dir():
            return ""
        try:
            from PIL import Image
            from tesserocr import PSM, RIL, PyTessBaseAPI

            if self.api is None:
                self.api = PyTessBaseAPI(path=str(folder), lang=settings.ocr_languages, psm=PSM.SPARSE_TEXT)
            api = self.api
            try:
                with Image.open(io.BytesIO(jpeg)) as image:
                    api.SetImage(image)
                    api.Recognize()
                    it = api.GetIterator()
                    output = []
                    while it:
                        if it.Confidence(RIL.TEXTLINE) >= settings.ocr_min_confidence:
                            output.append((it.GetUTF8Text(RIL.TEXTLINE) or "").strip())
                        if not it.Next(RIL.TEXTLINE):
                            break
                    return "\n".join(output).strip()[:6000]
            finally:
                api.Clear()
                api.ClearAdaptiveClassifier()
        except (ImportError, RuntimeError, OSError):
            log.warning("tesserocr_unavailable")
            return ""


def read_board(jpeg: bytes) -> str:
    with BoardReader() as reader:
        return reader(jpeg)


def _cli(jpeg: bytes) -> str:
    try:
        run = subprocess.run(
            [settings.tesseract_cmd, "stdin", "stdout", "-l", settings.ocr_languages, "--psm", "11", "tsv"],
            input=jpeg,
            capture_output=True,
            timeout=18,
            check=True,
        )
        lines = {}
        for row in csv.DictReader(io.StringIO(run.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE):
            if row["level"] == "5" and float(row["conf"]) >= settings.ocr_min_confidence:
                key = (row["block_num"], row["par_num"], row["line_num"])
                lines.setdefault(key, []).append(row["text"])
        return "\n".join(" ".join(words) for words in lines.values()).strip()[:6000]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        log.warning("board_ocr_unavailable")
        return ""


def formula_changed(a: str, b: str) -> bool:
    tokens = r"\d+(?:\.\d+)?|[+=<>−*/^∫√±×÷-]"
    return bool(a and b and re.findall(tokens, a) != re.findall(tokens, b))


@dataclass
class Sample:
    time: float
    jpeg: bytes
    digest: str
    gray: np.ndarray
    ink: np.ndarray
    color: np.ndarray
    phash: str
    sharpness: float
    obstruction: float
    shape: tuple
    text: str = ""
    start: float = 0
    hits: int = 1

    @property
    def quality(self):
        return np.log1p(self.sharpness) - 14 * self.obstruction


def describe(jpeg, time, transform=None):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    small = cv2.resize(image, SIZE, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    if transform is not None:
        gray = cv2.warpPerspective(gray, transform, SIZE)
    color = np.asarray(cv2.mean(small)[:3])
    # Top-hat isolates light chalk, black-hat isolates dark strokes on light boards.
    light = cv2.mean(gray)[0] > 130
    op = cv2.MORPH_BLACKHAT if light else cv2.MORPH_TOPHAT
    strokes = cv2.morphologyEx(gray, op, np.ones((11, 11), np.uint8))
    ink = (strokes > 32).astype(np.uint8)
    # Large solid foreground regions extending toward the floor are likely occluders.
    # Penalize blown highlights on a dark board without penalizing white slides.
    base = float(np.median(gray))
    solid = (np.abs(gray.astype(np.float32) - base) > 52).astype(np.uint8)
    solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((13, 13), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(solid)
    blocked = sum(float(area) for x, y, w, h, area in stats[1:] if h > 85 and y + h > 210)
    glare = np.count_nonzero((gray > 249) & (solid > 0)) if base < 170 else 0
    dct = cv2.dct(cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32))[:8, :8]
    phash = np.packbits(dct > np.median(dct)).tobytes().hex()
    sharp = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    return Sample(
        time,
        jpeg,
        hashlib.sha256(jpeg).hexdigest(),
        gray,
        ink,
        color,
        phash,
        sharp,
        (blocked + glare) / gray.size,
        image.shape[:2],
        start=time,
    )


def register(a, b):
    """Compensate for small camera translations on textured boards for analysis only."""
    if min(cv2.countNonZero(a.ink), cv2.countNonZero(b.ink)) < 300:
        return
    if cv2.countNonZero(cv2.absdiff(a.ink, b.ink)) < 300:
        return
    (dx, dy), confidence = cv2.phaseCorrelate(a.ink.astype(np.float32), b.ink.astype(np.float32))
    if confidence < 0.35 or not 0.65 < max(abs(dx), abs(dy)) < 9:
        return
    mat = np.float32([[1, 0, -round(dx)], [0, 1, -round(dy)]])
    aligned = cv2.warpAffine(b.ink, mat, SIZE)
    if cv2.norm(a.ink, aligned, cv2.NORM_L1) < cv2.norm(a.ink, b.ink, cv2.NORM_L1) * 0.7:
        b.ink = aligned
        b.gray = cv2.warpAffine(b.gray, mat, SIZE, borderMode=cv2.BORDER_REPLICATE)


def changes(a, b):
    """Count lost / added strokes allowing one pixel of registration error."""
    kernel = np.ones((3, 3), np.uint8)
    lost = cv2.countNonZero(a.ink & (1 - cv2.dilate(b.ink, kernel)))
    gained = cv2.countNonZero(b.ink & (1 - cv2.dilate(a.ink, kernel)))
    # A single glyph edit may sit entirely inside the dilation tolerance.
    delta = cv2.absdiff(a.gray, b.gray)
    if cv2.countNonZero((delta > 75).astype(np.uint8)) < 500:
        changed = (delta > 75).astype(np.uint8)
        lost = max(lost, cv2.countNonZero(changed & a.ink & (1 - b.ink)))
        gained = max(gained, cv2.countNonZero(changed & b.ink & (1 - a.ink)))
    return lost, gained


class BoardTracker:
    def __init__(self, sensitivity, similarity, interval, dedupe=True, reader=read_board):
        self.reader = reader
        self.sensitivity = sensitivity
        self.similarity = similarity
        self.interval = interval
        self.dedupe = dedupe
        self.best = None
        self.pending = None
        self.transform = None
        self.seen = []
        self.blank = False

    def similar(self, a, b):
        if a.digest == b.digest:
            return True
        if max(abs(a.color - b.color)) > 25 or (int(a.phash, 16) ^ int(b.phash, 16)).bit_count() > 14:
            return False
        if a.text and b.text and (
            formula_changed(a.text, b.text)
            or SequenceMatcher(None, a.text, b.text).ratio() < self.similarity
        ):
            return False
        if ssim(a.gray, b.gray) < self.similarity:
            return False
        return max(changes(a, b)) < max(7, int(self.sensitivity * 500))

    def finish(self):
        a = self.best
        self.best = None
        if a is None:
            return None
        if self.dedupe and any(s.digest == a.digest for s in self.seen):
            return None
        a.text = a.text or self.reader(a.jpeg)
        if self.dedupe and any(self.similar(s, a) for s in self.seen):
            return None
        # Keep small descriptors for global repeat detection, never whole video frames.
        self.seen.append(replace(a, jpeg=b""))
        return a

    def feed(self, jpeg, time):
        if self.best and hashlib.sha256(jpeg).hexdigest() == self.best.digest:
            self.blank = False
            self.best.hits += 1
            self.pending = None
            return None
        b = describe(jpeg, time, self.transform)
        if b is None:
            return None
        if self.best is None:
            self.transform = board_transform(b.gray)
            self.best = describe(jpeg, time, self.transform) if self.transform is not None else b
            return None
        a = self.best
        count, new_count = cv2.countNonZero(a.ink), cv2.countNonZero(b.ink)
        if new_count < 12 and count >= 30:
            self.blank = True
            self.pending = None
            return None
        if count < 12 and new_count >= 30:
            self.best = b
            self.pending = None
            return None
        scene = max(abs(a.color - b.color)) > 38
        if b.obstruction > a.obstruction + 0.035 and b.obstruction > 0.045:
            return None
        if not scene and (
            a.obstruction > b.obstruction + 0.045
            or (count and a.sharpness < b.sharpness * 0.12 and ssim(a.gray, b.gray) > self.similarity)
        ):
            self.best = b
            self.best.start = a.start
            return None
        if count and b.sharpness < a.sharpness * 0.12 and not scene and new_count < count * 1.5:
            return None
        if not scene:
            register(a, b)
        lost, gained = changes(a, b)
        noise = max(7, int(self.sensitivity * 500))
        # A sign or exponent can be smaller than the visual tolerance.
        # Only run this extra OCR comparison on localized, ambiguous changes.
        possible_edit = not scene and 2 <= lost < noise and 2 <= gained < 3 * noise
        if possible_edit and settings.ocr_backend != "off":
            a.text = a.text or self.reader(a.jpeg)
            b.text = self.reader(b.jpeg)
            if formula_changed(a.text, b.text):
                lost = gained = noise
        if not scene and not self.blank and lost < noise:
            # More content on the same board supersedes the earlier partial capture.
            if gained >= noise or b.quality > a.quality + 0.05:
                b.start = a.start
                b.hits += a.hits
                self.best = b
            else:
                a.hits += 1
            self.pending = None
            return None
        if not scene and gained < noise and lost > count * settings.board_erase_fraction:
            # Keep the last complete state through progressive erasing.
            self.blank = True
            return None
        # A replacement, including a local edit such as x=2 -> x=3, must persist.
        if not self.blank:
            if self.pending is None:
                self.pending = b
                return None
            if self.similar(self.pending, b):
                if b.quality <= self.pending.quality + 0.05:
                    b = self.pending
            elif max(abs(self.pending.color - b.color)) > 25 or changes(self.pending, b)[0] >= noise:
                self.pending = b
                return None
            if time - a.start < self.interval:
                return None
        out = self.finish()
        self.pending = None
        self.blank = False
        self.transform = board_transform(
            cv2.cvtColor(
                cv2.resize(cv2.imdecode(np.frombuffer(b.jpeg, np.uint8), cv2.IMREAD_COLOR), SIZE),
                cv2.COLOR_BGR2GRAY,
            )
        )
        self.best = describe(b.jpeg, b.time, self.transform)
        self.best.text = b.text
        return out
