from __future__ import annotations

import io
import json
import math
import subprocess
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from app.core.config import settings
from app.services.boards import BoardReader, BoardTracker, ssim
from app.services.media import INPUT_OPTIONS, MAX_PIXELS


@dataclass
class ExtractedSlideCandidate:
    frame_index: int
    timestamp: float
    timestamp_formatted: str
    image_path: str
    sharpness: float
    phash: str
    width: int
    height: int
    ocr_text: str = ""
    content_hash: str = ""
    section_start: float = 0


def format_timestamp(seconds: float) -> str:
    """Format seconds into HH:MM:SS string."""
    s = max(0, round(seconds))
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    return f"{h:02d}:{m:02d}:{sec:02d}"


def get_video_info(video_path: str) -> dict:
    """Extract video duration, resolution, and fps using ffprobe."""
    command = [
        "ffprobe",
        "-v",
        "error",
        *INPUT_OPTIONS,
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,duration,r_frame_rate,nb_frames:format=duration",
        "-of",
        "json",
        video_path,
    ]
    try:
        proc = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=30
        )
        data = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("FFprobe could not read video metadata.") from exc

    streams = data.get("streams", [])
    if not streams:
        raise RuntimeError("No video stream found in the media file.")

    v_stream = streams[0]
    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        raise ValueError("Unsupported video dimensions.")

    durations = []
    for stream in (v_stream, data.get("format", {})):
        value = stream.get("duration")
        if value in (None, "N/A", ""):
            continue
        seconds = float(value)
        if not math.isfinite(seconds) or seconds > settings.slide_max_duration_minutes * 60:
            raise ValueError("Invalid video duration or duration limit exceeded.")
        durations.append(seconds)
    duration = max(durations, default=0)
    if duration <= 0:
        raise ValueError("Video duration unavailable.")

    fps = 30.0
    r_frame_rate = v_stream.get("r_frame_rate", "30/1")
    if "/" in r_frame_rate:
        num, den = r_frame_rate.split("/", 1)
        try:
            den_val = float(den)
            fps = float(num) / den_val if den_val > 0 else 30.0
        except ValueError:
            fps = 30.0

    return {"width": width, "height": height, "duration": duration, "fps": fps}


def compute_dhash(image_gray: np.ndarray, hash_size: int = 16) -> str:
    """Compute difference hash (dHash) for fast perceptual comparison."""
    # Resize to (hash_size + 1, hash_size)
    resized = cv2.resize(image_gray, (hash_size + 1, hash_size), interpolation=cv2.INTER_AREA)
    # Compare adjacent pixels
    diff = resized[:, 1:] > resized[:, :-1]
    # Convert binary array to hex string
    decimal_val = 0
    hex_str = []
    for index, val in enumerate(diff.flatten()):
        if val:
            decimal_val += 1 << (index % 4)
        if index % 4 == 3:
            hex_str.append(hex(decimal_val)[2:])
            decimal_val = 0
    if decimal_val:
        hex_str.append(hex(decimal_val)[2:])
    return "".join(hex_str)


def hamming_distance(hash1: str, hash2: str) -> int:
    """Calculate Hamming distance between two hex hashes."""
    if len(hash1) != len(hash2):
        return 256
    x = int(hash1, 16) ^ int(hash2, 16)
    return x.bit_count()


def compute_sharpness(image_gray: np.ndarray) -> float:
    """Compute image sharpness score using variance of the Laplacian."""
    return float(cv2.Laplacian(image_gray, cv2.CV_64F).var())


def compute_structural_similarity(img1_gray: np.ndarray, img2_gray: np.ndarray) -> float:
    return ssim(img1_gray, img2_gray)


class SlideExtractor:
    """Computer-vision slide extraction engine using FFmpeg and OpenCV."""

    def __init__(
        self,
        sample_fps: float = 1.0,
        output_width: int = 1280,
        min_interval_seconds: float = 1.5,
        detection_threshold: float = 0.02,
        similarity_threshold: float = 0.88,
        max_slides: int = 200,
        duplicate_removal: bool = True,
    ):
        self.sample_fps = max(0.2, min(5.0, sample_fps))
        self.output_width = max(640, min(1920, output_width))
        self.min_interval_seconds = max(0.5, min_interval_seconds)
        self.detection_threshold = max(0.005, min(0.2, detection_threshold))
        self.similarity_threshold = max(0.70, min(0.99, similarity_threshold))
        self.duplicate_removal = duplicate_removal
        self.max_slides = max(1, min(500, max_slides))

    def samples(self, video_path: str, duration: float):
        """Stream JPEGs. Storage grows with accepted boards, not lecture length."""
        if not 0 < duration <= settings.slide_max_duration_minutes * 60:
            raise ValueError("Invalid video duration or duration limit exceeded.")
        rate = min(self.sample_fps, settings.max_sampled_frames / duration)
        command = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            *INPUT_OPTIONS,
            "-i",
            video_path,
            "-an",
            "-t",
            str(settings.slide_max_duration_minutes * 60),
            "-vf",
            f"fps={rate}:round=up,scale={self.output_width}:1920:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-frames:v",
            str(settings.max_sampled_frames),
            "-q:v",
            "2",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-",
        ]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            pending = bytearray()
            index = 0
            # wait(timeout) alone doesn't bound a blocked read from the decoder pipe.
            deadline = threading.Timer(3600, proc.kill)
            deadline.daemon = True
            deadline.start()
            try:
                while block := proc.stdout.read(65536):
                    pending.extend(block)
                    while (end := pending.find(b"\xff\xd9")) >= 0:
                        yield index, index / rate, bytes(pending[: end + 2])
                        del pending[: end + 2]
                        index += 1
                    if len(pending) > 16_000_000:
                        raise RuntimeError("Invalid frame stream")
                if proc.wait(timeout=30) or not index:
                    raise RuntimeError("FFmpeg could not decode the video.")
            finally:
                deadline.cancel()
                if proc.poll() is None:
                    proc.kill()

    def extract_candidate_frames(self, video_path: str, temp_frames_dir: str, progress_callback=None):
        """Compatibility adapter for callers requesting individual frame files."""
        folder = Path(temp_frames_dir)
        folder.mkdir(parents=True, exist_ok=True)
        frames = []
        for idx, timestamp, jpeg in self.samples(video_path, get_video_info(video_path)["duration"]):
            path = folder / f"frame_{idx:06d}.jpg"
            path.write_bytes(jpeg)
            frames.append((idx, timestamp, str(path)))
        if progress_callback:
            progress_callback(35, f"Sampled {len(frames)} frames")
        return frames

    def analyze_and_deduplicate(
        self,
        candidates: Iterable,
        output_dir: str,
        progress_callback: Callable[[float, str], None] | None = None,
        duration: float = 0,
    ) -> list[ExtractedSlideCandidate]:
        folder = Path(output_dir)
        folder.mkdir(parents=True, exist_ok=True)
        accepted = []

        def save(frame):
            if frame is None:
                return
            number = len(accepted) + 1
            filename = f"slide_{number:04d}.jpg"
            (folder / filename).write_bytes(frame.jpeg)
            with Image.open(io.BytesIO(frame.jpeg)) as image:
                image.thumbnail((480, 270), Image.Resampling.LANCZOS)
                image.save(folder / f"slide_{number:04d}_thumb.jpg", "JPEG", quality=85)
            h, w = frame.shape
            accepted.append(
                ExtractedSlideCandidate(
                    number,
                    frame.time,
                    format_timestamp(frame.time),
                    filename,
                    frame.sharpness,
                    frame.phash,
                    w,
                    h,
                    frame.text,
                    frame.digest,
                    frame.start,
                )
            )

        self.processed = 0
        with BoardReader() as reader:
            tracker = BoardTracker(self.detection_threshold, self.similarity_threshold,
                                   self.min_interval_seconds, self.duplicate_removal, reader)
            for idx, time, source in candidates:
                self.processed += 1
                save(tracker.feed(source if isinstance(source, bytes) else Path(source).read_bytes(), time))
                if progress_callback and idx % 5 == 0:
                    progress_callback(
                        25 + 55 * min(1, time / duration) if duration else 35,
                        f"Comparing boards · {idx + 1} frames",
                    )
                if len(accepted) >= self.max_slides:
                    break
            if len(accepted) < self.max_slides:
                save(tracker.finish())
        return accepted
