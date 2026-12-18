"""Offline benchmark: WAV preparation only, no network, model or user data."""

import statistics
import time
import tracemalloc
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import transcription


def test_pcm_reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "lecture.wav"
    seconds = 1800
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        frame = np.arange(16000, dtype="<i2").tobytes()
        for _ in range(seconds):
            wav.writeframesraw(frame)

    def mock_transcribe(audio: np.ndarray, **kwargs: object) -> tuple[list, SimpleNamespace]:
        return [], SimpleNamespace(duration=len(audio) / 16000)

    monkeypatch.setattr(
        transcription, "get_whisper_model", lambda: SimpleNamespace(transcribe=mock_transcribe)
    )
    if hasattr(transcription.settings, "whisper_chunk_seconds"):
        monkeypatch.setattr(transcription.settings, "whisper_chunk_seconds", 300)
    assert transcription.transcribe_audio(str(path)) == ([], None, seconds)  # Warm the file cache.
    timings, peaks = [], []
    for _ in range(5):
        tracemalloc.start()
        started = time.perf_counter()
        assert transcription.transcribe_audio(str(path)) == ([], None, seconds)
        timings.append((time.perf_counter() - started) * 1000)
        peaks.append(tracemalloc.get_traced_memory()[1] / 1024**2)
        tracemalloc.stop()
    print(f"median {statistics.median(timings):.2f} ms, peak {max(peaks):.2f} MiB")
    # A single whole-file int16 allocation is already ~55 MiB. Allow headroom
    # over the 300 s working set without accepting that regression.
    assert max(peaks) < 48, "PCM preparation should keep only a bounded window"
