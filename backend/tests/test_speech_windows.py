from __future__ import annotations

import math
import wave
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.config import settings
from app.services import transcription


def _wav(path: Path, samples: np.ndarray) -> str:
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(samples.tobytes())
    return str(path)


def test_bounded_pcm_offsets_words_and_quality(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "whisper_chunk_seconds", 30)
    monkeypatch.setattr(settings, "whisper_word_timestamps", True)
    pcm = np.full(61 * 16000, 500, dtype="<i2")
    pcm[28 * 16000 : 29 * 16000] = 0  # prefer the end of the pause over a split mid-word
    lengths, progress = [], []

    def decode(audio: np.ndarray, **options: object) -> tuple[list, SimpleNamespace]:
        assert len(audio) <= 30 * 16000 and audio.dtype == np.float32
        assert options["word_timestamps"] and options["vad_filter"]
        lengths.append(len(audio))
        words = [
            SimpleNamespace(word=" नमस्ते", start=0.2, end=1, probability=0.9),
            SimpleNamespace(word="noise", start=1, end=1, probability=0.9),
        ]
        segment = SimpleNamespace(text="नमस्ते", start=0.2, end=1, avg_logprob=math.log(0.8), words=words)
        return [segment], SimpleNamespace(language="hi")

    monkeypatch.setattr(transcription, "get_whisper_model", lambda: SimpleNamespace(transcribe=decode))
    rows, language, duration = transcription.transcribe_audio(
        _wav(tmp_path / "test.wav", pcm), progress.append
    )
    assert (language, duration) == ("hi", 61)
    assert sum(lengths) == len(pcm)
    assert [row["segment_index"] for row in rows] == [0, 1, 2]
    assert [row["start"] for row in rows] == pytest.approx([0.2, 29.2, 59.2])
    assert rows[2]["words"] == [{"word": "नमस्ते", "start": 59.2, "end": 60.0, "probability": 0.9}]
    assert rows[2]["confidence"] == pytest.approx(0.8)
    assert progress == sorted(progress) and progress[-1] == 1.0


def test_gpu_lazy_failure_retries_window_once_on_cpu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "whisper_chunk_seconds", 30)
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_cpu_fallback", True)
    devices = []

    def load(*, cpu: bool = False) -> SimpleNamespace:
        devices.append("cpu" if cpu else "cuda")

        def rows() -> Iterator[SimpleNamespace]:
            yield SimpleNamespace(text="complete" if cpu else "partial", start=0, end=1)
            if not cpu:
                raise RuntimeError("CUDA out of memory")

        return SimpleNamespace(transcribe=lambda *a, **kw: (rows(), SimpleNamespace(language="en")))

    monkeypatch.setattr(transcription, "get_whisper_model", load)
    path = _wav(tmp_path / "test.wav", np.full(31 * 16000, 500, dtype="<i2"))
    rows, _, _ = transcription.transcribe_audio(path)
    assert devices == ["cuda", "cpu", "cpu"]
    assert [(row["text"], row["start"]) for row in rows] == [("complete", 0.0), ("complete", 30.0)]


@pytest.mark.parametrize(("fallback", "error"), [(False, "CUDA allocation failed"), (True, "Bad input")])
def test_no_fallback_when_disabled_or_not_gpu_error(
    monkeypatch: pytest.MonkeyPatch, fallback: bool, error: str
) -> None:
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_cpu_fallback", fallback)

    def load(*, cpu: bool = False) -> None:
        assert not cpu
        raise RuntimeError(error)

    monkeypatch.setattr(transcription, "get_whisper_model", load)
    with pytest.raises(RuntimeError, match=error):
        transcription.transcribe_audio("unused")
