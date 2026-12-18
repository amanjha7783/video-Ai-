"""Keep test databases and generated media outside the developer's workspace."""

import os
import tempfile
from pathlib import Path

import pytest

_root = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
root = Path(_root.name)
os.environ.update(
    DATABASE_URL=f"sqlite:///{root.as_posix()}/test.db",
    UPLOADS_DIR=str(root / "uploads"),
    SLIDES_DIR=str(root / "slides"),
    TEMP_DIR=str(root / "temp"),
    LLM_API_KEY="",
    LLM_BASE_URL="",
    LLM_LOCAL_MODEL="",
    LLM_CPU_FALLBACK="false",
    OCR_BACKEND="off",
    HF_HUB_OFFLINE="1",
    ENVIRONMENT="test",
    CORS_ORIGINS="http://localhost:5173",
    SECRET_KEY=os.urandom(32).hex(),
    WORKER_MODE="manual",
    STORAGE_BACKEND="local",
    RATE_LIMIT_PER_MINUTE="10000",
    DIARIZATION_MODEL="",
)


@pytest.fixture
def lecture():
    import uuid

    from fastapi.testclient import TestClient
    from PIL import Image

    from app.database import SessionLocal
    from app.main import app
    from app.models import Slide, TranscriptSegment, User, Video
    from app.security import create_access_token
    from app.services.slide_pipeline import get_video_slides_dir

    with TestClient(app) as client, SessionLocal() as db:
        uid, vid = (str(uuid.uuid4()) for _ in range(2))
        db.add(User(id=uid, email=f"{uid}@example.org", password_hash="unused"))
        db.add(
            Video(
                id=vid,
                user_id=uid,
                title="Algebra",
                source_type="upload",
                duration=90,
                language="hi",
                status="ready",
            )
        )
        db.flush()
        folder = get_video_slides_dir(uid, vid)
        for i, color in enumerate(["red", "blue", "red"]):
            Image.new("RGB", (320, 180), color).save(folder / f"{i}.jpg")
            db.add(
                Slide(
                    video_id=vid,
                    user_id=uid,
                    image_filename=f"{i}.jpg",
                    slide_index=i + 1,
                    timestamp_seconds=i * 30 + 5,
                    section_start=i * 30,
                    timestamp_formatted=f"00:0{i // 2}:{i % 2 * 30 + 5:02}",
                    ocr_text=f"x = {i}",
                )
            )
        for i, sentence in enumerate(["हिन्दी গণিত π = 3.14", "For example solve x = 1"]):
            db.add(
                TranscriptSegment(video_id=vid, segment_index=i, text=sentence, start=i * 30 + 2, end=i * 30 + 14)
            )
        db.commit()
        client.headers["Authorization"] = "Bearer " + create_access_token(uid)
        yield client, f"/api/videos/{vid}"
