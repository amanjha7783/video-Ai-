import hashlib
import subprocess
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.core.config import settings


def _matches_container(header: bytes, suffix: str) -> bool:
    """Cheap ingress check only. The worker still probes the video stream and duration."""
    if suffix in {".mp4", ".mov", ".m4v"}:
        return len(header) >= 12 and header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}
    if suffix in {".webm", ".mkv"}:
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if suffix == ".avi":
        return header.startswith(b"RIFF") and header[8:12] == b"AVI "
    if suffix in {".mpg", ".mpeg"}:
        return header.startswith((b"\x00\x00\x01\xba", b"\x00\x00\x01\xb3"))
    return False


def save_upload(file: UploadFile, destination: Path) -> tuple[int, str]:
    """Stream from FastAPI's spool in a sync route; never overwrite an existing object."""
    limit = settings.max_upload_mb * 1024**2
    if file.size is not None and file.size > limit:
        raise HTTPException(413, "File exceeds the configured upload limit.")
    mime = (file.content_type or "").split(";", 1)[0].strip().lower()
    if (
        mime
        and not mime.startswith("video/")
        and mime not in {"application/octet-stream", "application/mp4", "application/x-matroska"}
    ):
        raise HTTPException(415, "Expected a video file.")

    size = 0
    digest = hashlib.sha256()
    output = destination.open("xb")
    try:
        with output:
            while chunk := file.file.read(1024 * 1024):
                if size + len(chunk) > limit:
                    raise HTTPException(413, "File exceeds the configured upload limit.")
                if not size and not _matches_container(chunk, destination.suffix.lower()):
                    raise HTTPException(415, "Media header does not match a supported video container.")
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            if not size:
                raise HTTPException(400, "The uploaded file is empty.")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return size, digest.hexdigest()


# Input-only arguments shared by the probe, audio extraction and frame sampler.
# Block network protocols and playlist demuxers. This is not an OS sandbox.
MAX_PIXELS = 8192 * 4320
INPUT_OPTIONS = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,webm,avi,mpeg,mpegts,asf,flv",
    "-max_pixels",
    str(MAX_PIXELS),
    "-threads",
    "2",
)


def extract_audio(video_path: str, audio_path: str) -> None:
    Path(audio_path).parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        *INPUT_OPTIONS,
        "-i",
        video_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-af",
        "highpass=f=65",
        "-t",
        str(settings.slide_max_duration_minutes * 60),
        "-c:a",
        "pcm_s16le",
        audio_path,
    ]
    try:
        completed = subprocess.run(
            command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60 * 60
        )
    except FileNotFoundError as exc:
        raise RuntimeError("FFmpeg is not installed or not available in PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Audio extraction timed out. Try a shorter video.") from exc
    if completed.returncode != 0 or not Path(audio_path).is_file():
        raise RuntimeError("No decodable audio stream was found.")
