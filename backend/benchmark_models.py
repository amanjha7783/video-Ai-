"""Isolated local OCR and speech benchmarks. No upload or network fallback."""
import argparse
import hashlib
import json
import os
import statistics
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from time import perf_counter

from evaluate import score


def timed(fn, n=3):
    measurements = []
    result = fn()  # warm model and filesystem
    for _ in range(n):
        start = perf_counter()
        if fn() != result:
            raise RuntimeError("Different predictions between runs. Compare quality separately.")
        measurements.append(1000 * (perf_counter() - start))
    return result, round(statistics.median(measurements), 2)


def ocr():
    from test_boards import board

    from app.services import boards

    references = ["Linear algebra", "Speed and distance", "Example number 3", "Calculus", "x + 3 = 7"]
    frames = [board(text) for text in references]
    def scan():
        with getattr(boards, "BoardReader", LegacyReader)() as reader:
            return [reader(frame) for frame in frames]

    class LegacyReader:
        def __enter__(self):
            return boards.read_board

        def __exit__(self, *_):
            pass

    predictions, ms = timed(scan, n=5)
    if not any(predictions):
        raise RuntimeError("No OCR result. Check tesserocr and traineddata.")
    labels = [{"reference": a, "prediction": b} for a, b in zip(references, predictions, strict=True)]
    return {"frames": len(labels), "median_ms": ms, "score": score({"speech": labels}),
            "predictions": predictions, "tesserocr": version("tesserocr")}


def speech(clip, reference, models, device):
    from app.core.config import settings
    from app.services.media import extract_audio
    from app.services.transcription import transcribe_audio

    settings.whisper_cpu_fallback = False  # never label a CPU result as GPU
    settings.whisper_device = device
    with tempfile.TemporaryDirectory() as folder:
        audio = str(Path(folder) / "audio.wav")
        extract_audio(str(clip), audio)
        with clip.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        for variant in models:
            settings.whisper_model, settings.whisper_compute_type = variant.split(":", 1)
            (rows, lang, duration), ms = timed(lambda: transcribe_audio(audio))
            prediction = " ".join(s["text"] for s in rows)
            metrics = score({"speech": [{"reference": reference, "prediction": prediction}]})
            yield {"variant": variant, "device": device, "language": lang, "seconds": duration,
                   "sha256": digest, "median_ms": ms, "score": metrics,
                   "faster-whisper": version("faster-whisper"), "ctranslate2": version("ctranslate2")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clip", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--models", nargs="+", default=["base:int8", "base:float32"])
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--ocr", action="store_true", help="Requires tesserocr and English traineddata")
    args = parser.parse_args()
    if bool(args.clip) != bool(args.reference) or not (args.clip or args.ocr):
        parser.error("Use --ocr and/or supply both --clip and --reference")
    os.environ.update(HF_HUB_OFFLINE="1", WHISPER_THREADS="4", WHISPER_WORD_TIMESTAMPS="false",
                      DIARIZATION_MODEL="", OCR_BACKEND="tesserocr", OCR_LANGUAGES="eng",
                      WHISPER_CHUNK_SECONDS="300", WHISPER_MULTILINGUAL="true", OCR_MIN_CONFIDENCE="55")
    sys.path.insert(0, str(Path(__file__).parent / "tests"))
    if args.ocr:
        print(json.dumps(ocr(), indent=2))
    if args.clip:
        for report in speech(args.clip, args.reference.read_text(encoding="utf-8-sig"), args.models, args.device):
            print(json.dumps(report, indent=2))
