"""Offline API + separate worker smoke test on a short, permitted spoken lecture."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def database(root, postgres):
    if not postgres:
        yield f"sqlite:///{root.as_posix()}/smoke.db"
        return
    from sqlalchemy import create_engine, make_url

    url = make_url(os.environ["VM_TEST_POSTGRES_URL"])
    if url.drivername != "postgresql+psycopg" or url.host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use a disposable loopback PostgreSQL instance with psycopg and pgvector.")
    admin = create_engine(url, hide_parameters=True)
    schema = "vm_smoke_" + secrets.token_hex(12)
    with admin.begin() as conn:
        if not conn.exec_driver_sql("SELECT to_regtype('vector') IS NOT NULL").scalar():
            raise ValueError("Install vector in public on the disposable test server.")
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    try:
        isolated = url.update_query_dict({"options": f"-csearch_path={schema},public"})
        yield isolated.render_as_string(hide_password=False)
    finally:
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


def run(client, clip, query, worker):
    deadline = time.monotonic() + 600

    def wait():
        if worker.poll() is not None or time.monotonic() > deadline:
            raise RuntimeError("Worker exited or smoke test deadline exceeded.")
        time.sleep(0.5)

    def task(method, path, **kwargs):
        response = client.request(method, path, **kwargs)
        if response.status_code != 202:
            raise RuntimeError(f"Expected queued {method} task, got {response.status_code}")
        ticket = response.headers["location"]
        while response.status_code == 202:
            wait()
            response = client.get(ticket)
        return response.raise_for_status()

    creds = {"email": "smoke@example.org", "password": secrets.token_hex(24)}
    token = client.post("/api/auth/register", json=creds).raise_for_status().json()["access_token"]
    client.headers.update({"Authorization": "Bearer " + token, "Prefer": "respond-async"})

    def upload():
        with clip.open("rb") as stream:
            return client.post("/api/videos/upload", files={"file": (clip.name, stream, "video/mp4")}).raise_for_status().json()

    # Intentionally queue while no worker is running. A new process must pick it up.
    video = upload()
    if video["status"] != "queued":
        raise RuntimeError("Expected a durable queued upload")
    base = "/api/videos/" + video["id"]
    worker.start()
    while client.get("/api/ready/worker").status_code != 200:
        wait()
    while client.get("/api/account/usage").raise_for_status().json()["active_jobs"]:
        wait()
    status = client.get(base).raise_for_status().json()
    if status["rag_status"] != "indexed" or upload()["id"] != video["id"]:
        raise RuntimeError("Speech index or duplicate prevention failed")
    transcript = client.get(base + "/transcript").raise_for_status().json()
    slides = client.get(base + "/slides").raise_for_status().json()["slides"]
    if not slides or not transcript["segments"]:
        raise RuntimeError("Use a clip with speech and a legible board")
    answer = task("POST", base + "/chat", json={"question": query}).json()
    if not answer["sources"]:
        raise RuntimeError("No matching citation. Check your query and audio.")
    notes = task("POST", base + "/notes", json={"mode": "excerpts"}).json()
    section = notes["sections"][0]
    task("PATCH", base + "/notes", json={"revision": notes["revision"], "section": 0,
         "title": "Review", "explanation": section["explanation"]})
    pdf = task("GET", base + "/export?kind=notes&fmt=pdf")
    if not pdf.content.startswith(b"%PDF"):
        raise RuntimeError("Missing lecture PDF")
    client.delete(base).raise_for_status()
    if client.get(base).status_code != 404:
        raise RuntimeError("Deleted video still accessible")
    print(json.dumps({"indexed": True, "words": transcript["word_count"], "boards": len(slides),
                      "ocr_boards": sum(bool(s["ocr_text"]) for s in slides), "sources": len(answer["sources"]),
                      "pdf_bytes": len(pdf.content), "deleted": True}))


class Worker:
    process = None

    def start(self):
        self.process = subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=Path(__file__).resolve().parent)

    def poll(self):
        return self.process.poll()

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("--query", required=True)
    parser.add_argument("--postgres", action="store_true", help="Use disposable local VM_TEST_POSTGRES_URL")
    parser.add_argument("--ocr", choices=["off", "tesseract", "tesserocr"], default="off")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch, database(Path(scratch), args.postgres) as url:
        root = Path(scratch)
        os.environ.update(
            DATABASE_URL=url, ENVIRONMENT="test", SECRET_KEY=secrets.token_hex(32), WORKER_MODE="external",
            STORAGE_BACKEND="local", SLIDES_DIR=str(root / "slides"), UPLOADS_DIR=str(root / "uploads"),
            TEMP_DIR=str(root / "temp"), HF_HUB_OFFLINE="1", LLM_BASE_URL="", LLM_API_KEY="", LLM_LOCAL_MODEL="",
            WHISPER_DEVICE="cpu", WHISPER_MODEL="base", WHISPER_COMPUTE_TYPE="int8", WHISPER_THREADS="4",
            WHISPER_WORD_TIMESTAMPS="true", DIARIZATION_MODEL="", RERANKER_MODEL="", SLIDES_ENABLED="true",
            OCR_BACKEND=args.ocr, OCR_LANGUAGES="eng", SLIDE_MAX_CONCURRENT_JOBS="1",
            EMBEDDING_MODEL="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", EMBEDDING_DIMENSIONS="384",
        )
        from fastapi.testclient import TestClient

        from app.database import engine
        from app.main import app

        worker = Worker()
        try:
            with TestClient(app) as client:
                run(client, args.clip, args.query, worker)
        finally:
            worker.close()
            engine.dispose()


if __name__ == "__main__":
    main()
