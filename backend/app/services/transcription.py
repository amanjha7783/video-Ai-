from __future__ import annotations

import logging
import math
import threading
import wave
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from app.core.config import settings

_MODEL_LOCK = threading.Lock()
_RATE = 16000
Progress = Callable[[float], None]
Segment = dict[str, Any]


@lru_cache(maxsize=2)
def _load_model(model_id: str, device: str, compute_type: str, threads: int) -> Any:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("faster-whisper is not installed. Install backend requirements.") from exc
    return WhisperModel(model_id, device=device, compute_type=compute_type, cpu_threads=max(1, threads))


def get_whisper_model(*, cpu: bool = False) -> Any:
    # lru_cache by itself can construct the same expensive model on concurrent misses.
    with _MODEL_LOCK:
        return _load_model(
            settings.whisper_model,
            "cpu" if cpu else settings.whisper_device,
            "int8" if cpu else settings.whisper_compute_type,
            settings.whisper_threads,
        )


@lru_cache(maxsize=1)
def speaker_pipeline() -> Any:
    from pyannote.audio import Pipeline

    return Pipeline.from_pretrained(settings.diarization_model, token=settings.hf_token or None)


def label_speakers(segments: list[Segment], audio_path: str) -> None:
    result = speaker_pipeline()(audio_path)
    annotation = getattr(result, "speaker_diarization", result)
    turns = list(annotation.itertracks(yield_label=True))
    for segment in segments:
        matches = [
            (min(turn.end, segment["end"]) - max(turn.start, segment["start"]), str(label))
            for turn, _, label in turns
        ]
        duration, name = max(matches, default=(0, ""))
        if duration > 0:
            segment["speaker"] = name


def _read_window(wav: wave.Wave_read) -> np.ndarray | None:
    """Prefer a quiet 20 ms boundary in the final two seconds; consume every sample once."""
    start = wav.tell()
    frames = min(wav.getnframes() - start, settings.whisper_chunk_seconds * _RATE)
    pcm = np.frombuffer(wav.readframes(frames), dtype="<i2")
    if len(pcm) != frames:
        raise ValueError("Truncated PCM stream.")
    if not np.any(pcm):
        return None
    if wav.tell() < wav.getnframes() and frames >= 2 * _RATE:
        tail = pcm[-2 * _RATE :].astype(np.float32).reshape(-1, _RATE // 50)
        energy = np.mean(tail * tail, axis=1)
        quiet = np.flatnonzero(energy < 150**2)
        if quiet.size:
            frames -= (len(energy) - 1 - int(quiet[-1])) * (_RATE // 50)
            wav.setpos(start + frames)
    audio = pcm[:frames].astype(np.float32)
    audio /= 32768
    return audio


def _words(segment: Any, start: float, end: float, offset: float) -> list[Segment]:
    words = []
    for item in getattr(segment, "words", None) or ():
        if not all(math.isfinite(v) for v in (item.start, item.end, item.probability)):
            continue
        left, right = max(item.start, start), min(item.end, end)
        if right > left and item.word.strip() and 0 <= item.probability <= 1:
            words.append(
                {
                    "word": item.word.strip(),
                    "start": float(left + offset),
                    "end": float(right + offset),
                    "probability": float(item.probability),
                }
            )
    return words


def _decode(
    model: Any, audio: str | np.ndarray, offset: float, progress: Progress | None
) -> tuple[list[Segment], str | None, float | None]:
    segments_iter, info = model.transcribe(
        audio,
        task="transcribe",
        language=None,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 600, "speech_pad_ms": 250},
        condition_on_previous_text=False,
        multilingual=settings.whisper_multilingual,
        word_timestamps=settings.whisper_word_timestamps,
        no_speech_threshold=0.6,
        language_detection_segments=3,
    )
    duration = len(audio) / _RATE if isinstance(audio, np.ndarray) else getattr(info, "duration", None)
    if getattr(info, "duration_after_vad", None) == 0:
        return [], None, duration
    segments = []
    for segment in segments_iter:
        text = segment.text.strip()
        if not text or getattr(segment, "no_speech_prob", 0) > 0.8:
            continue
        if not math.isfinite(segment.start) or not math.isfinite(segment.end):
            continue
        start = max(0.0, segment.start)
        end = min(segment.end, duration) if duration else segment.end
        if end <= start:
            continue
        row: Segment = {
            "text": text,
            "start": float(offset + start),
            "end": float(offset + end),
            "speaker": None,
        }
        logprob = getattr(segment, "avg_logprob", None)
        if logprob is not None and math.isfinite(logprob):
            # A model score, not a calibrated probability that the transcript is correct.
            row["confidence"] = math.exp(min(0.0, logprob))
        if settings.whisper_word_timestamps and (words := _words(segment, start, end, offset)):
            row["words"] = words
        segments.append(row)
        if progress:
            progress(offset + end)
    return segments, getattr(info, "language", None) if segments else None, duration


class WhisperDecoder:
    """One job keeps its selected device. A failed lazy GPU iterator never publishes partial rows."""

    def __init__(self) -> None:
        self.cpu_fallback = False

    def decode(
        self, audio: str | np.ndarray, offset: float, progress: Progress | None
    ) -> tuple[list[Segment], str | None, float | None]:
        if not self.cpu_fallback:
            try:
                return _decode(get_whisper_model(), audio, offset, progress)
            except (RuntimeError, OSError, ValueError, MemoryError) as exc:
                gpu = settings.whisper_device.lower() in {"cuda", "auto"}
                device_error = any(
                    marker in str(exc).lower()
                    for marker in ("cuda", "cublas", "cudnn", "gpu", "out of memory", "unsupported compute")
                )
                if not (gpu and settings.whisper_cpu_fallback and device_error):
                    raise
                logging.getLogger(__name__).warning("speech_gpu_unavailable_using_cpu")
                self.cpu_fallback = True
        return _decode(get_whisper_model(cpu=True), audio, offset, progress)


def transcribe_audio(
    audio_path: str, progress: Progress | None = None
) -> tuple[list[Segment], str | None, float | None]:
    decoder = WhisperDecoder()
    if Path(audio_path).suffix.lower() != ".wav":
        # Compatibility for standalone callers. The worker always supplies normalized WAV.
        segments, language, duration = decoder.decode(audio_path, 0, None)
        if progress and duration:
            progress(1.0)
    else:
        segments = []
        speech_seconds: Counter[str] = Counter()
        with wave.open(str(audio_path), "rb") as wav:
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, _RATE, 2):
                raise ValueError("Expected mono 16 kHz PCM")
            duration = wav.getnframes() / _RATE
            reported = 0.0

            def advance(seconds: float) -> None:
                nonlocal reported
                if progress and seconds > reported:
                    reported = seconds
                    progress(min(1.0, seconds / duration))

            while wav.tell() < wav.getnframes():
                offset = wav.tell() / _RATE
                audio = _read_window(wav)
                if audio is not None:
                    rows, lang, _ = decoder.decode(audio, offset, advance)
                    segments.extend(rows)
                    if lang:
                        speech_seconds[lang] += sum(row["end"] - row["start"] for row in rows)
                    del audio
                advance(wav.tell() / _RATE)
        language = speech_seconds.most_common(1)[0][0] if speech_seconds else None
    for index, segment in enumerate(segments):
        segment["segment_index"] = index
    if settings.diarization_model and segments:
        try:
            label_speakers(segments, audio_path)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, AttributeError):
            logging.getLogger(__name__).warning("diarization_unavailable")
    return segments, language, duration
