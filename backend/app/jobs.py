"""Transactional media queue. The DB, not the API process, owns pending work."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import and_, event, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database import SessionLocal
from app.models import ProcessingJob as Job
from app.models import SlideExtractionJob as BoardJob
from app.models import StoredObject, User, Video, WorkerPulse

log = logging.getLogger(__name__)
ACTIVE = ("pending", "running", "retrying")


@dataclass(frozen=True)
class Lease:
    video_id: str
    token: str
    speech: bool
    slide_job_id: str | None


class LeaseLost(RuntimeError):
    pass


_current: ContextVar[Lease | None] = ContextVar("media_lease", default=None)


def lock_owner(db: Session, user_id: str) -> None:
    # Serialize admission for one owner across processes, including SQLite writers.
    db.execute(update(User).where(User.id == user_id).values(id=user_id))


def usage(db: Session, user_id: str) -> dict[str, int]:
    used, unmeasured = (
        db.query(
            func.coalesce(func.sum(Video.size_bytes), 0), func.count(Video.id) - func.count(Video.size_bytes)
        )
        .filter(Video.user_id == user_id, Video.media_filename.is_not(None))
        .one()
    )
    active = db.query(Job).join(Video).filter(Video.user_id == user_id, Job.status.in_(ACTIVE)).count()
    reserved = (
        db.query(func.coalesce(func.sum(StoredObject.size_bytes), 0))
        .filter_by(user_id=user_id, state="ticket")
        .scalar()
    )
    return {
        "used_bytes": int(used),
        "reserved_bytes": int(reserved),
        "unmeasured_files": unmeasured,
        "limit_bytes": settings.max_storage_mb_per_user * 1024**2,
        "active_jobs": active,
        "job_limit": settings.max_active_jobs_per_user,
    }


def check_capacity(db: Session, user_id: str, size: int = 0, *, new_job: bool = True) -> None:
    summary = usage(db, user_id)
    if new_job and summary["active_jobs"] >= summary["job_limit"]:
        raise HTTPException(429, "Processing limit reached. Wait for a lecture to finish.")
    if size and summary["used_bytes"] + summary["reserved_bytes"] + size > summary["limit_bytes"]:
        raise HTTPException(413, "Media storage limit reached. Remove a lecture before uploading.")


def enqueue(
    db: Session, video: Video, *, speech: bool = False, slide_id: str | None = None, recovering: bool = False
) -> Job:
    """Caller holds the owner lock. A single commit publishes all records."""
    job = db.get(Job, video.id)
    if job and job.status in ACTIVE:
        raise HTTPException(409, "This lecture is already being processed.")
    if not recovering:
        check_capacity(db, video.user_id)
    if not job:
        job = Job(video_id=video.id)
        db.add(job)
    job.speech, job.slide_job_id = speech, slide_id
    job.status, job.attempts, job.available_at = "pending", 0, int(time.time())
    job.lease_token = job.lease_until = job.heartbeat_at = job.deadline = job.error_code = None
    return job


def resume_jobs() -> None:
    """Import interrupted pre-lease rows once. Never reset a live worker lease."""
    with SessionLocal() as db:
        ids = select(BoardJob.video_id).where(BoardJob.status.in_(("pending", "processing")))
        legacy = (
            db.query(Video.id, Video.user_id)
            .filter(
                or_(Video.status.in_(("queued", "processing")), Video.id.in_(ids)),
                ~Video.id.in_(select(Job.video_id)),
            )
            .all()
        )
        for vid, owner in legacy:
            # API and worker processes can bootstrap concurrently. Recheck under
            # the same admission lock used for a new upload, not just on INSERT.
            lock_owner(db, owner)
            video = db.get(Video, vid)
            if not video or db.get(Job, vid):
                db.rollback()
                continue
            boards = (
                db.query(BoardJob)
                .filter(BoardJob.video_id == vid, BoardJob.status.in_(("pending", "processing")))
                .order_by(BoardJob.created_at.desc())
                .all()
            )
            for older in boards[1:]:
                older.status = older.current_stage = "cancelled"
            enqueue(
                db,
                video,
                speech=video.status in ("queued", "processing"),
                slide_id=boards[0].id if boards else None,
                recovering=True,
            )
            db.commit()


def _eligible(now):
    return or_(
        and_(Job.status.in_(("pending", "retrying")), Job.available_at <= now),
        and_(Job.status == "running", Job.lease_until <= now),
    )


def _failure(db: Session, job: Job, code: str, *, retry: bool) -> None:
    job.status = "retrying" if retry else "failed"
    job.error_code = code[:64]
    job.lease_token = job.lease_until = None
    job.available_at = int(time.time()) + min(300, 5 * 2 ** max(0, job.attempts - 1))
    video = db.get(Video, job.video_id)
    if job.speech and video and video.status != "ready":
        video.status = "queued" if retry else "failed"
        video.stage = job.status
        if retry:
            video.progress = 0
        video.error_message = (
            "Temporary failure. Retrying." if retry else "Processing failed. Check the media and retry."
        )
    board = db.get(BoardJob, job.slide_job_id) if job.slide_job_id else None
    if board and board.status not in ("completed", "cancelled"):
        board.status = "pending" if retry else "failed"
        board.current_stage = job.status
        if retry:
            board.progress = board.total_frames_processed = board.total_slides_detected = 0
        board.error_message = None if retry else "Extraction failed. Check media and retry."


def _settled(db: Session, job: Job) -> bool:
    """Reconcile results already committed before the worker lost its lease."""
    video = db.get(Video, job.video_id)
    board = db.get(BoardJob, job.slide_job_id) if job.slide_job_id else None
    if job.speech and video and video.status not in ("ready", "failed"):
        return False
    if board and board.status not in ("completed", "cancelled", "failed"):
        return False
    if not video or (job.speech and video.status == "failed") or (board and board.status == "failed"):
        job.status = "failed"
    elif not job.speech and (not board or board.status == "cancelled"):
        job.status = "canceled"
    else:
        job.status = "completed"
    job.lease_token = job.lease_until = job.error_code = None
    return True


def claim() -> Lease | None:
    now = int(time.time())
    with SessionLocal() as db:
        # Compare-and-set after the candidate read works on both SQLite and PostgreSQL.
        query = select(Job.video_id).where(_eligible(now)).order_by(Job.available_at, Job.video_id).limit(8)
        for vid in db.scalars(query).all():
            token = str(uuid.uuid4())
            changed = db.execute(
                update(Job)
                .where(Job.video_id == vid, _eligible(now))
                .values(
                    status="running",
                    attempts=Job.attempts + 1,
                    lease_token=token,
                    lease_until=now + min(settings.job_timeout_seconds, settings.job_lease_seconds),
                    deadline=now + settings.job_timeout_seconds,
                    heartbeat_at=now,
                )
            ).rowcount
            if not changed:
                db.rollback()
                continue
            job = db.get(Job, vid)
            if job.attempts > 1 and _settled(db, job):
                # Crash between publishing the last result and finish(). Do not
                # count another attempt, replay work, or fail a published job.
                job.attempts -= 1
                db.commit()
                continue
            if job.attempts > settings.job_max_attempts:
                job.attempts -= 1
                _failure(db, job, "lease_expired", retry=False)
                db.commit()
                continue
            lease = Lease(vid, token, job.speech, job.slide_job_id)
            db.commit()
            return lease
    return None


def _owns(lease, now):
    return and_(
        Job.video_id == lease.video_id,
        Job.status == "running",
        Job.lease_token == lease.token,
        Job.lease_until > now,
        Job.deadline > now,
    )


def heartbeat(lease: Lease) -> bool:
    now = int(time.time())
    with SessionLocal() as db:
        deadline = db.scalar(select(Job.deadline).where(_owns(lease, now)))
        if not deadline:
            return False
        changed = db.execute(
            update(Job)
            .where(_owns(lease, now))
            .values(heartbeat_at=now, lease_until=min(deadline, now + settings.job_lease_seconds))
        ).rowcount
        db.commit()
        return bool(changed)


def fence_worker(session: Session, lease: Lease | None = None) -> None:
    """Lock the current claim before a short publication transaction or file swap."""
    lease = lease or _current.get()
    if not lease:
        return
    locked = session.execute(
        update(Job).where(_owns(lease, int(time.time()))).values(heartbeat_at=Job.heartbeat_at)
    ).rowcount
    if not locked:
        raise LeaseLost("Work was cancelled or reassigned.")


def worker_session() -> Session:
    """Fence every worker commit, including final transcript and gallery publication."""
    db = SessionLocal()
    lease = _current.get()
    if lease:

        @event.listens_for(db, "before_commit")
        def fence(session: Session) -> None:
            if not session.in_nested_transaction():
                fence_worker(session, lease)

    return db


def _maintain(lease: Lease, stopped: threading.Event) -> None:
    while not stopped.wait(min(settings.job_timeout_seconds, settings.job_lease_seconds) / 3):
        try:
            if not heartbeat(lease):
                return
        except SQLAlchemyError:
            log.warning('{"event":"heartbeat_unavailable"}')


def finish(lease: Lease, error: Exception | None = None) -> None:
    with SessionLocal() as db:
        owned = db.execute(
            update(Job).where(_owns(lease, int(time.time()))).values(heartbeat_at=Job.heartbeat_at)
        ).rowcount
        if not owned:
            return
        job = db.get(Job, lease.video_id)
        if not _settled(db, job):
            # A disabled extraction worker or a premature return must never leave
            # "pending" outputs stranded behind a "completed" queue row.
            code = type(error).__name__ if error else "incomplete_result"
            _failure(
                db,
                job,
                code,
                retry=job.attempts < settings.job_max_attempts
                and not isinstance(error, (ValueError, HTTPException)),
            )
        db.commit()


def run_next() -> bool:
    from app.main import process_jobs

    lease = claim()
    if not lease:
        return False
    stopped = threading.Event()
    keeper = threading.Thread(target=_maintain, args=(lease, stopped), daemon=True)
    keeper.start()
    context = _current.set(lease)
    try:
        process_jobs(lease.video_id, lease.slide_job_id, lease.speech)
    except Exception as exc:
        # Media codecs and model providers raise third-party exception types.
        # Capture the category, not tracebacks containing source URLs or paths.
        log.exception('{"event":"job_error","type":"%s"}', type(exc).__name__, exc_info=False)
        finish(lease, exc)
    else:
        finish(lease)
    finally:
        _current.reset(context)
        stopped.set()
        keeper.join(timeout=1)
    return True


def serve(stop: threading.Event) -> None:
    from app.learning import expire_tasks, run_learning
    from app.storage import clean_local, sync_one

    next_cleanup = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_cleanup:
                expire_tasks()
                next_cleanup = time.monotonic() + 300
            # Alternate work classes so uploads can't permanently starve study requests or deletes.
            cleaned = clean_local()
            studied = run_learning()
            if stop.is_set():
                break
            processed = run_next()
            if stop.is_set():
                break
            synced = sync_one()
            if not (cleaned or studied or processed or synced):
                stop.wait(0.8)
        except Exception as exc:
            log.exception('{"event":"worker_loop_error","type":"%s"}', type(exc).__name__, exc_info=False)
            stop.wait(5)


PULSE_INTERVAL = 15


def worker_online(db: Session) -> bool:
    cutoff = int(time.time()) - 3 * PULSE_INTERVAL
    return db.scalar(select(WorkerPulse.id).where(WorkerPulse.seen > cutoff).limit(1)) is not None


def _pulse(pool_id: str, online: bool) -> None:
    now = int(time.time())
    with SessionLocal.begin() as db:
        db.query(WorkerPulse).filter(WorkerPulse.seen <= now - 3 * PULSE_INTERVAL).delete()
        if online:
            db.merge(WorkerPulse(id=pool_id, seen=now))
        else:
            db.query(WorkerPulse).filter_by(id=pool_id).delete()


def _monitor(stop: threading.Event, workers: list[threading.Thread]) -> None:
    pool_id = str(uuid.uuid4())
    while True:
        online = not stop.is_set() and any(worker.is_alive() for worker in workers)
        try:
            _pulse(pool_id, online)
        except SQLAlchemyError:
            log.warning('{"event":"worker_pulse_failed"}')
        if not online:
            return
        stop.wait(PULSE_INTERVAL)


def start_pool(stop: threading.Event) -> list[threading.Thread]:
    workers = [
        threading.Thread(target=serve, args=(stop,), daemon=True, name=f"media-{i}")
        for i in range(settings.slide_max_concurrent_jobs)
    ]
    for worker in workers:
        worker.start()
    monitor = threading.Thread(target=_monitor, args=(stop, workers), daemon=True, name="worker-pulse")
    monitor.start()
    return [monitor, *workers]
