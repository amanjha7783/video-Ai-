"""Visual comparison for slide PDFs. Only the analysis copies are resized or masked."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from app.services.boards import SIZE


@dataclass
class SlideView:
    image: np.ndarray
    preview: np.ndarray
    insets: dict[tuple[int, int], tuple[int, int]]


def _corner_window(corner):
    """Find two continuous seams meeting at the inside corner of a video inset."""
    # Coordinates start at the outermost pixel of the page. Only consider small
    # windows touching both edges, never a fixed crop of the slide.
    patch = corner[:104, :160].astype(np.int16)
    horizontal = np.abs(np.diff(patch, axis=0)) > 14
    vertical = np.abs(np.diff(patch, axis=1)) > 14
    widths = np.arange(1, patch.shape[1])
    heights = np.arange(1, patch.shape[0])[:, None]
    # Use the fraction of each edge that is visible. A slide grid may extend
    # past the camera frame, and a pale wall may blend into the slide.
    top = horizontal[:, :-1].cumsum(axis=1) / widths
    side = vertical[:-1, :].cumsum(axis=0) / heights
    candidates = (
        (widths >= 40)
        & (heights >= 28)
        & (widths >= heights * 0.8)
        & (widths <= heights * 2.4)
        & (top >= 0.55)
        & (side >= 0.55)
        & (top + side >= 1.4)
    )
    if not candidates.any():
        return None
    y, x = np.unravel_index(np.argmax(candidates * top * side), candidates.shape)
    h, w = int(y) + 1, int(x) + 1
    # Flat boxes and diagrams also have straight borders. Look for a range of
    # sustained tones inside the seam before treating it as a camera view.
    histogram = np.bincount(patch[:h, :w].ravel(), minlength=256)
    if np.count_nonzero(histogram >= max(3, h * w // 1000)) < 48:
        return None
    return h, w


def _describe(path: Path) -> SlideView:
    source = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if source is None:
        raise ValueError(f"Could not read slide image {path.name}.")
    image = cv2.resize(source, SIZE, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    insets = {}
    for dy, dx in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
        inset = _corner_window(gray[::dy, ::dx])
        if inset:
            insets[dy, dx] = inset
    return SlideView(image, cv2.resize(image, (32, 18), interpolation=cv2.INTER_AREA), insets)


def _same_slide(first: SlideView, other: SlideView) -> bool:
    # Reject different layouts cheaply before comparing individual pixels.
    if cv2.norm(first.preview, other.preview, cv2.NORM_L1) > 24 * first.preview.size:
        return False
    # Take the absolute difference in color before converting to luminance so
    # changes in colored annotations remain visible.
    delta = cv2.cvtColor(cv2.absdiff(first.image, other.image), cv2.COLOR_BGR2GRAY)
    for corner in first.insets.keys() & other.insets.keys():
        h, w = first.insets[corner]
        h2, w2 = other.insets[corner]
        if abs(h - h2) <= 3 and abs(w - w2) <= 3:
            dy, dx = corner
            region = delta[::dy, ::dx][: max(h, h2) + 1, : max(w, w2) + 1]
            # Replacing an entire corner illustration is a content change.
            if cv2.countNonZero(cv2.compare(region, 32, cv2.CMP_GT)) < region.size * 0.5:
                region[:] = 0

    # At 512 x 288, moving a mouse pointer usually leaves two tiny marks.
    # Large, faint annotations and small, high-contrast glyphs both matter.
    if cv2.countNonZero(cv2.compare(delta, 22, cv2.CMP_GT)) > 90:
        return False
    strong = cv2.compare(delta, 40, cv2.CMP_GT)
    if cv2.countNonZero(strong) > 36 or cv2.countNonZero(cv2.compare(delta, 110, cv2.CMP_GT)) > 12:
        return False
    if not cv2.countNonZero(strong):
        return True
    # Preserve thin additions such as a new underline even if few pixels changed.
    return all(w <= 7 and h <= 10 for _, _, w, h, _ in cv2.connectedComponentsWithStats(strong)[2][1:])


def slide_representatives(slides: Sequence[dict], base_dir: Path) -> list[int | None]:
    """Map each capture to the first selected occurrence of the same slide."""
    result, views = [], []
    for index, slide in enumerate(slides):
        name = slide.get("image_filename") or slide.get("image_path")
        if not name or not (base_dir / name).is_file():
            result.append(None)
            continue
        view = _describe(base_dir / name)
        match = next((i for i, previous in reversed(views) if _same_slide(previous, view)), None)
        if match is None:
            views.append((index, view))
            match = index
        result.append(match)
    return result


def unique_pdf_slides(slides: Sequence[dict], base_dir: Path) -> list[dict]:
    matches = slide_representatives(slides, base_dir)
    return [slide for i, slide in enumerate(slides) if matches[i] == i]
