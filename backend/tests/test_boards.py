import cv2
import numpy as np
import pytest

from app.services import boards
from app.services.slide_extractor import SlideExtractor


def board(*lines, white=False, blocked=False, blur=False):
    image = np.full((360, 640, 3), 245 if white else 35, dtype=np.uint8)
    for i, line in enumerate(lines):
        cv2.putText(
            image,
            line,
            (50, 74 + i * 65),
            cv2.FONT_HERSHEY_SIMPLEX,
            1,
            (25,) * 3 if white else (240,) * 3,
            2,
            cv2.LINE_AA,
        )
    if blocked:
        cv2.rectangle(image, (120, 30), (265, 360), (135,) * 3, -1)
    if blur:
        image = cv2.GaussianBlur(image, (13, 13), 4)
    return cv2.imencode(".jpg", image)[1].tobytes()


def extract(path, sequence):
    return SlideExtractor().analyze_and_deduplicate(
        [(i, float(i), jpeg) for i, jpeg in enumerate(sequence)], str(path)
    )


@pytest.mark.parametrize("white", [True, False])
def test_accumulation_erase_and_return(tmp_path, white):
    first = board("Linear algebra", white=white)
    full = board("Linear algebra", "x = 4", "y = x + 3", white=white)
    new = board("Calculus", "dy/dx", white=white)
    result = extract(tmp_path, [first, first, full, full, board(white=white), new, new, full, full])
    assert [r.timestamp for r in result] == [2, 5]
    assert result[0].section_start == 0
    assert (tmp_path / result[0].image_path).read_bytes() == full


def test_occlusion_blur_and_sharpness(tmp_path):
    lines = ["Force and mass", "F = ma", "a = F/m"]
    clear = board(*lines)
    covered = board(*lines, blocked=True)
    result = extract(tmp_path, [board(*lines, blur=True), clear, covered, covered, clear])
    assert len(result) == 1
    assert (tmp_path / result[0].image_path).read_bytes() == clear


def test_small_equation_edit(tmp_path):
    lines = ["Linear algebra and examples", "Solve the following", "x + y = 10"]
    a, b = (board(*lines, f"x = {x}") for x in [2, 3])
    result = extract(tmp_path, [a, a, b, b, a, a])
    assert len(result) == 2
    assert [r.timestamp for r in result] == [0, 2]


def test_ocr_formula_overrides_visual_match():
    a = boards.describe(board("Algebra"), 0)
    b = boards.describe(board("Algebra"), 1)
    b.digest = "different"
    a.text, b.text = "Solve x = 5", "Solve x = 6"
    assert not boards.BoardTracker(0.02, 0.88, 1).similar(a, b)


def test_ocr_cache_is_bounded_and_job_local(monkeypatch):
    calls = []
    monkeypatch.setattr(boards.settings, "ocr_backend", "tesserocr")
    monkeypatch.setattr(boards.BoardReader, "_native", lambda self, jpeg: calls.append(jpeg) or "")
    with boards.BoardReader() as reader:
        reader(b"a")
        reader(b"a")
        assert calls == [b"a"]
        for i in range(80):
            reader(bytes([i]))
        assert len(reader.results) <= 64
    assert not reader.results
    boards.read_board(b"a")
    assert calls.count(b"a") == 2


def test_ignore_one_frame_cut_and_camera_wobble(tmp_path):
    a = board("First topic", "y = 3x + 1")
    transition = board("Loading", white=True)
    img = cv2.imdecode(np.frombuffer(a, dtype=np.uint8), cv2.IMREAD_COLOR)
    shift = cv2.warpAffine(img, np.float32([[1, 0, 5], [0, 1, 0]]), (640, 360), borderMode=cv2.BORDER_REPLICATE)
    moved = cv2.imencode(".jpg", shift)[1].tobytes()
    result = extract(tmp_path, [a, a, transition, a, moved, moved])
    assert len(result) == 1
