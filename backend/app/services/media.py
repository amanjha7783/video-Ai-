import os
from app.core.config import settings
import subprocess
from pathlib import Path


def extract_audio(video_path: str, audio_path: str) -> None:
    Path(audio_path).parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mov,matroska,webm,avi,mpeg,mpegts,asf,flv",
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
        completed = subprocess.run(command, capture_output=True, text=True, timeout=60 * 60)
    except FileNotFoundError as exc:
        raise RuntimeError("FFmpeg is not installed or not available in PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Audio extraction timed out. Try a shorter video.") from exc
    if completed.returncode != 0 or not os.path.exists(audio_path):
        raise RuntimeError("No decodable audio stream was found.")
