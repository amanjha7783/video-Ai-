"""Owner-scoped data portability and opt-in lecture retention."""
import argparse
import json
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.core.config import settings
from app.database import SessionLocal
from app.jobs import ACTIVE
from app.models import (
    Chapter,
    ChatMessage,
    LearningTask,
    LectureNote,
    NoteEdit,
    ProcessingJob,
    Slide,
    SlideExtractionJob,
    StudyMaterial,
    Summary,
    TranscriptSegment,
    Translation,
    User,
    Video,
)


def export_records(db, owner):
    """NDJSON in bounded batches. Never serialize a User, a JWT or a signed URL."""
    def line(kind, record):
        return json.dumps({"type": kind, "data": jsonable_encoder(record)}, ensure_ascii=False) + "\n"

    uid = owner.id
    yield line("account", {"id": uid, "email": owner.email, "created_at": owner.created_at})
    # Explicit allowlist: adding credentials to a model cannot expose them here.
    for model, fields in (
        (Video, "id title source_type duration language created_at size_bytes status original_segments"),
        (TranscriptSegment, "video_id segment_index text start end speaker confidence words"),
        (Translation, "video_id language segments stale created_at"),
        (Slide, "video_id id slide_index timestamp_seconds section_start included ocr_text"),
        (Chapter, "video_id title summary start end"),
        (LectureNote, "video_id language content"),
        (NoteEdit, "video_id language start title explanation created_at"),
        (Summary, "video_id kind language content created_at"),
        (ChatMessage, "video_id role content sources created_at"),
        (StudyMaterial, "video_id kind language content created_at"),
    ):
        stmt = select(*(getattr(model, field) for field in fields.split()))
        if model is not Video:
            stmt = stmt.join(Video, Video.id == model.video_id)
        if model in (Slide, ChatMessage):
            stmt = stmt.where(model.user_id == uid)
        rows = db.execute(stmt.where(Video.user_id == uid).execution_options(yield_per=32))
        for record in rows.mappings():
            yield line(model.__tablename__, dict(record))


def retention(*, apply=False, limit=100):
    """Only expire whole inactive lectures. Recheck after admission locks are held."""
    if settings.retention_days <= 0:
        return {"enabled": False, "eligible": 0, "removed": 0}

    from app.main import _lock_video_work, delete_video

    cutoff = datetime.now(UTC) - timedelta(days=settings.retention_days)
    eligible = select(Video.id, Video.user_id).where(
        Video.created_at < cutoff, Video.status.in_(("ready", "failed")),
        ~Video.id.in_(select(ProcessingJob.video_id).where(ProcessingJob.status.in_(ACTIVE))),
        ~Video.id.in_(select(SlideExtractionJob.video_id).where(SlideExtractionJob.status.in_(("pending", "processing")))),
        ~Video.id.in_(select(LearningTask.video_id).where(LearningTask.status.in_(("pending", "running")))),
    )
    with SessionLocal() as db:
        candidates = db.execute(eligible.order_by(Video.created_at).limit(limit)).all()
    removed = 0
    if apply:
        for vid, uid in candidates:
            with SessionLocal() as db:
                owner = db.get(User, uid)
                if not owner:
                    continue
                try:
                    _lock_video_work(db, vid, owner)
                    if db.scalar(eligible.where(Video.id == vid)):
                        delete_video(vid, owner, db)
                        removed += 1
                except HTTPException as exc:
                    if exc.status_code not in (404, 409):
                        raise
    return {"enabled": True, "eligible": len(candidates), "removed": removed}


def main():
    parser = argparse.ArgumentParser(description="Review expired lectures or apply configured retention.")
    parser.add_argument("--apply", action="store_true", help="Permanently delete up to 100 expired lectures")
    args = parser.parse_args()
    print(json.dumps(retention(apply=args.apply)))


if __name__ == "__main__":
    main()
