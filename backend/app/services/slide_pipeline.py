from __future__ import annotations

import logging
import tempfile
import time
from contextlib import closing
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.database import SessionLocal
from app.models import BoardVector, LectureNote, Slide, SlideExtractionJob, Video
from app.services.embeddings import embed_texts
from app.services.providers.registry import get_provider
from app.services.slide_export import generate_slide_pdf, generate_slide_zip
from app.services.slide_extractor import SlideExtractor, get_video_info

BASE_DIR = Path(__file__).resolve().parents[2]
UPLOADS_DIR = Path(settings.uploads_dir)
if not UPLOADS_DIR.is_absolute():
    UPLOADS_DIR = (BASE_DIR / UPLOADS_DIR).resolve()

SLIDES_DIR = Path(settings.slides_dir)
if not SLIDES_DIR.is_absolute():
    SLIDES_DIR = (BASE_DIR / SLIDES_DIR).resolve()

TEMP_DIR = Path(settings.temp_dir)
if not TEMP_DIR.is_absolute():
    TEMP_DIR = (BASE_DIR / TEMP_DIR).resolve()

SLIDES_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)


def get_video_slides_dir(user_id: str, video_id: str) -> Path:
    """Get absolute directory for a video's extracted slides."""
    p = SLIDES_DIR / str(user_id) / str(video_id)
    p.mkdir(parents=True, exist_ok=True)
    return p


def run_slide_extraction_job(video_id: str, job_id: str, user_settings: Optional[dict[str, Any]] = None) -> None:
    """Execute the full slide extraction pipeline as a background task."""
    db: Session = SessionLocal()
    scratch = tempfile.TemporaryDirectory(dir=TEMP_DIR)
    target = None
    published = False
    last_update = 0.0

    def checkpoint():
        state = db.query(SlideExtractionJob.status).filter_by(id=job_id).scalar()
        if state != "processing":
            raise RuntimeError("Extraction cancelled.")

    try:
        job = db.query(SlideExtractionJob).filter(SlideExtractionJob.id == job_id).first()
        video = db.query(Video).filter(Video.id == video_id).first()

        if (
            not job
            or not video
            or job.status not in {"pending", "processing"}
            or job.video_id != video.id
            or job.user_id != video.user_id
        ):
            return

        cfg = user_settings or {}
        sample_fps = float(cfg.get("sample_fps", settings.slide_sample_fps))
        output_width = int(cfg.get("output_width", settings.slide_output_width))
        min_interval = float(cfg.get("min_interval_seconds", settings.slide_min_interval_seconds))
        detection_thresh = float(cfg.get("detection_threshold", settings.slide_detection_threshold))
        similarity_thresh = float(cfg.get("similarity_threshold", settings.slide_similarity_threshold))
        duplicate_removal = bool(cfg.get("duplicate_removal", True))

        extractor = SlideExtractor(
            sample_fps=sample_fps,
            output_width=output_width,
            min_interval_seconds=min_interval,
            detection_threshold=detection_thresh,
            similarity_threshold=similarity_thresh,
            duplicate_removal=duplicate_removal,
            max_slides=settings.slide_max_extracted,
        )

        claimed = (
            db.query(SlideExtractionJob)
            .filter_by(id=job_id)
            .filter(SlideExtractionJob.status.in_(["pending", "processing"]))
            .update({"status": "processing", "current_stage": "resolving_source", "progress": 5.0})
        )
        if not claimed:
            return
        db.commit()

        # Step 1: Resolve video source file
        video_source_path: Path

        if video.status == "failed" and video.source_type in {"direct", "generic_extractor"}:
            raise ValueError("Retry the media download first.")
        if video.media_filename:
            video_source_path = UPLOADS_DIR / video.media_filename
            if not video_source_path.is_file():
                raise FileNotFoundError(f"Uploaded media file '{video.media_filename}' is missing from storage.")
        elif video.source_url:
            job.current_stage = "downloading_video"
            job.progress = 8.0
            db.commit()

            provider = get_provider(video.source_url)
            temp_video_path = Path(scratch.name) / "source.mp4"

            def download_progress(pct: float, msg: str) -> None:
                nonlocal last_update
                if time.monotonic() - last_update < 0.5:
                    return
                last_update = time.monotonic()
                checkpoint()
                job.progress = 8.0 + (pct * 0.17)
                job.current_stage = msg[:50]
                db.commit()

            meta = provider.download(video.source_url, str(temp_video_path), progress_callback=download_progress)
            checkpoint()
            if temp_video_path.stat().st_size > settings.slide_max_video_size_mb * 1024**2:
                raise ValueError("Downloaded file exceeds configured limit.")
            video_source_path = temp_video_path
            if meta.title and video.title.startswith("YouTube video"):
                video.title = meta.title
                db.commit()
        else:
            raise ValueError("Video has neither an uploaded file nor a valid source URL.")

        # Step 2: Probe video metadata with ffprobe
        info = get_video_info(str(video_source_path))
        if info.get("duration") and (not video.duration or video.duration <= 0):
            video.duration = float(info["duration"])
            db.commit()

        # Step 3: Extract candidate frames
        job.current_stage = "extracting_frames"
        job.progress = 25.0
        db.commit()

        root = get_video_slides_dir(str(video.user_id), str(video.id))
        # Never overwrite an existing gallery while a retry is still processing.
        target = Path(tempfile.mkdtemp(dir=root, prefix="run-"))
        video_slide_dir = target

        def analysis_progress(pct: float, msg: str) -> None:
            checkpoint()
            job.progress = pct
            job.current_stage = msg[:50]
            job.total_frames_processed = extractor.processed
            db.commit()

        with closing(extractor.samples(str(video_source_path), info["duration"])) as frames:
            accepted = extractor.analyze_and_deduplicate(
                frames,
                str(video_slide_dir),
                analysis_progress,
                info["duration"],
            )
        job.total_frames_processed = extractor.processed

        if not accepted:
            raise RuntimeError(
                "No distinct presentation slides could be detected in this video. "
                "Ensure the video contains presentation slides or try adjusting detection sensitivity."
            )

        job.total_slides_detected = len(accepted)
        job.current_stage = "saving_slides"
        job.progress = 82.0
        db.commit()

        checkpoint()
        vectors = {}
        texts = list(dict.fromkeys(s.ocr_text for s in accepted if s.ocr_text))
        if texts and video.rag_status == "indexed":
            job.current_stage = "indexing_board_text"
            db.commit()
            try:
                vectors = dict(zip(texts, embed_texts(texts)))
            except Exception:
                logging.getLogger(__name__).warning("board_vectors_unavailable")
            checkpoint()
        old_files = db.query(Slide.image_filename).filter_by(video_id=video.id).all()
        previous = {Path(name).parts[0] for (name,) in old_files if len(Path(name).parts) == 2}
        # Swap records only after all output files have been produced.
        db.query(LectureNote).filter_by(video_id=video.id).delete()
        db.query(Slide).filter(Slide.video_id == video.id).delete()

        saved_slides_info = []
        stored = []
        for slide_obj in accepted:
            db_slide = Slide(
                video_id=video.id,
                user_id=video.user_id,
                slide_index=slide_obj.frame_index,
                image_filename=f"{target.name}/{slide_obj.image_path}",
                thumbnail_filename=f"{target.name}/{slide_obj.image_path}".replace(".jpg", "_thumb.jpg"),
                timestamp_seconds=slide_obj.timestamp,
                timestamp_formatted=slide_obj.timestamp_formatted,
                width=slide_obj.width,
                height=slide_obj.height,
                perceptual_hash=slide_obj.phash,
                content_hash=slide_obj.content_hash,
                section_start=slide_obj.section_start,
                ocr_text=slide_obj.ocr_text,
            )
            db.add(db_slide)
            stored.append(db_slide)
            saved_slides_info.append(
                {
                    "slide_index": slide_obj.frame_index,
                    "image_filename": slide_obj.image_path,
                    "timestamp_formatted": slide_obj.timestamp_formatted,
                    "timestamp_seconds": slide_obj.timestamp,
                }
            )

        # Step 5: Generate PDF and ZIP export
        job.current_stage = "generating_pdf"
        job.progress = 90.0

        pdf_path = video_slide_dir / "slides.pdf"
        generate_slide_pdf(
            saved_slides_info,
            str(video_slide_dir),
            str(pdf_path),
            video_title=video.title,
        )
        job.pdf_filename = f"{target.name}/slides.pdf"

        zip_path = video_slide_dir / "slides.zip"
        generate_slide_zip(
            saved_slides_info,
            str(video_slide_dir),
            str(zip_path),
            video_title=video.title,
        )
        job.zip_filename = f"{target.name}/slides.zip"

        checkpoint()
        if vectors:
            db.flush()
            for slide in stored:
                if slide.ocr_text in vectors:
                    db.add(BoardVector(slide_id=slide.id, embedding=vectors[slide.ocr_text]))

        # Finalize job
        job.status = "completed"
        job.progress = 100.0
        job.current_stage = "completed"
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = None
        db.commit()

        published = True
        for name in previous:
            obsolete = (root / name).resolve()
            if name.startswith("run-") and obsolete.parent == root.resolve() and obsolete != target:
                shutil.rmtree(obsolete, ignore_errors=True)
    except Exception as exc:
        db.rollback()
        job = db.get(SlideExtractionJob, job_id)
        if job and job.status != "cancelled":
            logging.getLogger(__name__).warning("board_job_failed %s %s", job_id, type(exc).__name__)
            job.status = job.current_stage = "failed"
            job.error_message = (
                str(exc)[:300]
                if isinstance(exc, ValueError)
                else ("Extraction failed. Check media availability, FFmpeg and the sampling settings.")
            )
            db.commit()
    finally:
        if target and not published and target.resolve().parent == root.resolve():
            shutil.rmtree(target, ignore_errors=True)
        scratch.cleanup()
        db.close()
