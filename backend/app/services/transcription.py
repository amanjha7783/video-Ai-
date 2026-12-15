from functools import lru_cache
import logging
import wave
from pathlib import Path
import numpy as np
from app.core.config import settings


@lru_cache(maxsize=1)
def get_whisper_model():
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("faster-whisper is not installed. Install backend requirements.") from exc
    return WhisperModel(
        settings.whisper_model,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
        cpu_threads=max(1, settings.whisper_threads),
    )


@lru_cache(maxsize=1)
def speaker_pipeline():
    from pyannote.audio import Pipeline

    return Pipeline.from_pretrained(settings.diarization_model, token=settings.hf_token or None)


def label_speakers(segments, audio_path):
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


def transcribe_audio(audio_path: str, progress=None) -> tuple[list[dict], str | None, float | None]:
    audio = audio_path
    # FFmpeg already produced mono 16 kHz signed PCM. Avoid a second lossy decode
    # and PyAV version differences by passing Whisper the normalized samples.
    if Path(audio_path).suffix.lower() == ".wav":
        with wave.open(str(audio_path), "rb") as wav:
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, 16000, 2):
                raise ValueError("Expected mono 16 kHz PCM")
            audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32)
            audio /= 32768
            if not len(audio) or not np.any(audio):
                return [], None, len(audio) / 16000
    model = get_whisper_model()
    segments_iter, info = model.transcribe(
        audio,
        task="transcribe",
        language=None,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 600, "speech_pad_ms": 250},
        condition_on_previous_text=False,
        multilingual=settings.whisper_multilingual,
        no_speech_threshold=0.6,
        language_detection_segments=3,
    )
    duration = getattr(info, "duration", None)
    if getattr(info, "duration_after_vad", None) == 0:
        return [], None, duration
    segments = []
    for segment in segments_iter:
        text = segment.text.strip()
        if not text or segment.end <= segment.start or getattr(segment, "no_speech_prob", 0) > 0.8:
            continue
        end = min(segment.end, duration) if duration else segment.end
        if end <= segment.start:
            continue
        segments.append(
            dict(segment_index=len(segments), text=text, start=float(segment.start), end=float(end), speaker=None)
        )
        if progress and duration:
            progress(segment.end / duration)
    if settings.diarization_model and segments:
        try:
            label_speakers(segments, audio_path)
        except Exception:
            logging.getLogger(__name__).warning("diarization_unavailable")
    return segments, getattr(info, "language", None) if segments else None, duration
