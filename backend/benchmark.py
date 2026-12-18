"""Offline regression harness: run from backend with an optional permitted short MP4."""
import argparse
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clip", type=Path, help="Also run cached real speech and embedding models")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        root = Path(scratch)
        os.environ.update(
            DATABASE_URL=f"sqlite:///{root.as_posix()}/bench.db",
            UPLOADS_DIR=str(root / "uploads"), SLIDES_DIR=str(root / "slides"),
            TEMP_DIR=str(root / "temp"), ENVIRONMENT="development", STORAGE_BACKEND="local",
            WORKER_MODE="manual", HF_HUB_OFFLINE="1", OCR_BACKEND="off", LLM_LOCAL_MODEL="",
            LLM_BASE_URL="", LLM_API_KEY="", WHISPER_MODEL="base", WHISPER_DEVICE="cpu",
            WHISPER_COMPUTE_TYPE="int8", WHISPER_THREADS="4", DIARIZATION_MODEL="",
            EMBEDDING_MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        )
        sys.path.insert(0, str(Path(__file__).parent / "tests"))
        from fastapi.testclient import TestClient
        from test_boards import board, extract
        from test_slide_dedup import capture, write_slides

        from app.database import engine
        from app.main import app
        from app.services.rag import bm25
        from app.services.slide_dedup import slide_representatives
        from app.services.slide_export import generate_slide_pdf

        report = {}
        def measure(label, fn, n=5):
            times = []
            for _ in range(n):
                start = time.perf_counter()
                result = fn()
                times.append(1000 * (time.perf_counter() - start))
            report[label + "_ms"] = round(statistics.median(times), 2)
            return result

        simple = board("Linear algebra")
        full = board("Linear algebra", "x = 4", "y = x + 3")
        other = board("Calculus", "dy/dx")
        frames = [simple, simple, full, full, board(), other, other, full, full]
        matches = measure("boards", lambda: extract(root, frames))
        expected = {2: full, 5: other}
        correct = len({s.timestamp for s in matches if s.timestamp in expected})
        report.update(precision=correct / len(matches) if matches else 0, recall=correct / len(expected),
                      exact_originals=sum((root / s.image_path).read_bytes() == expected.get(s.timestamp)
                                          for s in matches))
        slides = write_slides(root, [capture(), capture(movement=36), capture(3), capture()])
        labels = slide_representatives(slides, root)
        report["duplicate_labels_correct"] = sum(
            (idx != label) == expected_duplicate
            for idx, (label, expected_duplicate) in enumerate(zip(labels, [False, True, False, True], strict=True))
        )
        measure("pdf", lambda: generate_slide_pdf(slides, str(root), str(root / "out.pdf")))
        texts = [f"गणित lesson {i} linear algebra example with equations" for i in range(1000)]
        measure("bm25_1000", lambda: bm25("गणित algebra 30", texts))
        with TestClient(app) as client:
            measure("health", lambda: client.get("/api/health").raise_for_status(), 30)
            if args.clip:
                from app.jobs import run_next
                with args.clip.open("rb") as stream:
                    report["clip_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
                login = client.post("/api/auth/register", json={"email":"synthetic@example.org",
                                    "password":os.urandom(20).hex()}).raise_for_status()
                client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
                def ingest():
                    with args.clip.open("rb") as stream:
                        response = client.post("/api/videos/upload", files={"file":("lecture.mp4", stream, "video/mp4")})
                    base = "/api/videos/" + response.raise_for_status().json()["id"]
                    while run_next():
                        pass
                    return base
                base = measure("cold_ingest", ingest, 1)
                second = measure("repeat_ingest", ingest, 1)
                report["same_video"] = base == second
                report["rag_status"] = client.get(base).json()["rag_status"]
                report["speech_words"] = client.get(base + "/transcript").json()["word_count"]
                report["boards_saved"] = client.get(base + "/slides").json()["total_slides"]
                res = measure("search", lambda: client.post(base + "/search", json={"query":"linear algebra"})
                              .raise_for_status().json())
                report["sources"] = len(res["results"])
        engine.dispose()
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

