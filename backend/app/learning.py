"""Run expensive, allow-listed learning operations outside the API process.

Existing clients can await the original JSON response. Prefer: respond-async
clients get a 202 and poll the same owner-scoped result through a short request.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import threading
import time
import uuid
from functools import wraps

from fastapi import Header, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import storage
from app.core.config import settings
from app.database import SessionLocal, engine
from app.jobs import lock_owner
from app.models import LearningTask as Task
from app.models import LocalCleanup, User, Video
from app.services.generation import signature
from app.services.slide_pipeline import SLIDES_DIR

log = logging.getLogger(__name__)
_handlers = {}
_PDF = "download_quick_notes"
_ARCHIVE = "export_slides_zip"
_FILES = {_PDF, "export_slides_pdf", "export_video"}
_MIME = {
    "pdf": "application/pdf", "md": "text/markdown", "txt": "text/plain",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_RESULT_TTL = 900


def _pdf_path(task):
    return _export_path(task, "pdf")


def _export_path(task, fmt):
    if fmt not in _MIME:
        raise ValueError("Unsupported export format")
    return storage.asset_path(SLIDES_DIR, f"{task.user_id}/{task.video_id}/exports/{task.id}.{fmt}")


def submit(action, *, video_id, user, db, **kwargs):
    uid = user.id
    lock_owner(db, uid)
    if not db.scalar(select(Video.id).where(Video.id == video_id, Video.user_id == uid)):
        raise HTTPException(404, "Video not found")
    if db.get(LocalCleanup, video_id):
        raise HTTPException(409, "Gallery cleanup is pending. Try again shortly.")
    arguments = jsonable_encoder(kwargs)
    key = signature([uid, video_id, action, arguments])
    now = int(time.time())
    existing = db.scalar(select(Task.id).where(Task.active_key == key, Task.expires > now))
    if existing:
        db.rollback()
        return existing, uid
    # Cleanup must also retire PDF artifacts. Never bulk-delete expired tasks here.
    db.query(Task).filter(Task.user_id == uid, Task.expires <= now, Task.active_key.is_not(None)).update(
        {Task.active_key: None})
    if db.query(Task).filter(Task.user_id == uid, Task.active_key.is_not(None)).count() >= settings.max_active_jobs_per_user:
        raise HTTPException(429, "Finish an existing study request before starting another.")
    task_id = str(uuid.uuid4())
    db.add(Task(id=task_id, user_id=uid, video_id=video_id, action=action, arguments=arguments,
                active_key=key, status="pending", created=now, expires=now + settings.job_timeout_seconds))
    db.commit()
    return task_id, uid


def result_response(db: Session, task_id: str, uid: str):
    task = db.query(Task).filter_by(id=task_id, user_id=uid).first()
    if not task or task.expires <= time.time():
        raise HTTPException(404, "Study request expired or not found.")
    if task.http_status:
        if task.action == _ARCHIVE and task.http_status == 200:
            # A reference to the existing gallery archive. The gallery owns its
            # lifecycle. Task expiry must not remove the underlying file.
            folder = storage.asset_path(SLIDES_DIR, f"{uid}/{task.video_id}")
            path = storage.asset_path(folder, task.result["archive"])
            if not path.is_file():
                raise HTTPException(410, "Gallery changed. Request the archive again.")
            return FileResponse(path, media_type="application/zip", filename=task.result["filename"])
        if task.action in _FILES and task.http_status == 200:
            fmt = task.result["format"]
            path = _export_path(task, fmt)
            if not path.is_file():
                raise HTTPException(410, "Export no longer available. Generate it again.")
            return FileResponse(path, media_type=_MIME[fmt], filename=task.result.get("filename", "quick-notes.pdf"))
        return JSONResponse(task.result, task.http_status)
    return JSONResponse({"task_id": task.id, "status": task.status}, 202,
                        headers={"Location": f"/api/tasks/{task.id}", "Retry-After": "1"})


def read_result(task_id: str, uid: str):
    with SessionLocal() as db:
        return result_response(db, task_id, uid)


def offload(handler):
    """Keep the original typed FastAPI body and dependencies in OpenAPI."""
    action = handler.__name__
    spec = inspect.signature(handler, eval_str=True)
    _handlers[action] = (handler, spec)

    @wraps(handler)
    async def dispatch(*, prefer="", **kwargs):
        plain_text = (action == "export_video" and kwargs.get("kind") != "notes"
                      and kwargs.get("fmt") in ("txt", "md"))
        if settings.worker_mode == "manual" or plain_text:
            # Text-only responses can stream directly. Manual mode is for offline tests.
            return await run_in_threadpool(handler, **kwargs)
        task_id, uid = await run_in_threadpool(submit, action, **kwargs)
        if "respond-async" in prefer.lower():
            return await run_in_threadpool(read_result, task_id, uid)
        while True:
            response = await run_in_threadpool(read_result, task_id, uid)
            if response.status_code != 202:
                return response
            await asyncio.sleep(1)

    dispatch.__signature__ = spec.replace(parameters=[
        *spec.parameters.values(),
        inspect.Parameter("prefer", inspect.Parameter.KEYWORD_ONLY, default=Header(""), annotation=str),
    ])
    return dispatch


class _UnitOfWork(Session):
    def commit(self):
        # Existing service functions have their own commit boundaries. The worker
        # atomically commits domain writes *and* the result, or neither on a crash.
        self.flush()


def _claim():
    # Preserve request order per lecture: concurrent translations or edits would
    # otherwise race each other's checkpoints. Different lectures can run in parallel.
    now = int(time.time())
    with SessionLocal() as db:
        busy = select(Task.video_id).where(Task.status == "running", Task.expires > now)
        candidate = db.execute(select(Task.id, Task.user_id, Task.video_id).where(
            Task.status == "pending", Task.expires > now, Task.video_id.not_in(busy)
        ).order_by(Task.created, Task.id).limit(1)).first()
        if not candidate:
            return None
        lock_owner(db, candidate.user_id)
        if db.scalar(busy.where(Task.video_id == candidate.video_id)):
            return None
        changed = db.execute(update(Task).where(Task.id == candidate.id, Task.status == "pending",
                             Task.expires > now).values(status="running",
                             lease_until=now + settings.job_lease_seconds)).rowcount
        db.commit()
        return candidate.id if changed else None


def _owned(task_id, now):
    return (Task.id == task_id, Task.status == "running", Task.expires > now, Task.lease_until > now)


def _renew(task_id, stop):
    while not stop.wait(settings.job_lease_seconds / 3):
        try:
            with SessionLocal() as db:
                now = int(time.time())
                changed = db.execute(update(Task).where(*_owned(task_id, now)).values(
                    lease_until=now + settings.job_lease_seconds)).rowcount
                db.commit()
                if not changed:
                    return
        except SQLAlchemyError:
            log.warning('{"event":"study_heartbeat_unavailable"}')


def run_learning() -> bool:
    task_id = _claim()
    if not task_id:
        return False
    stop = threading.Event()
    heartbeat = threading.Thread(target=_renew, args=(task_id, stop), daemon=True)
    heartbeat.start()
    try:
        _execute(task_id)
    finally:
        stop.set()
        heartbeat.join(timeout=1)
    return True


def _execute(task_id):

    with _UnitOfWork(bind=engine, autoflush=False) as db:
        task = db.get(Task, task_id)
        if not task or task.status != "running":
            return
        path = None
        try:
            handler, spec = _handlers[task.action]
            values = dict(task.arguments)
            if "payload" in values:
                values["payload"] = spec.parameters["payload"].annotation.model_validate(values["payload"])
            user = db.get(User, task.user_id)
            response = handler(video_id=task.video_id, user=user, db=db, **values)
            if task.action == _ARCHIVE:
                folder = storage.asset_path(SLIDES_DIR, f"{task.user_id}/{task.video_id}")
                archive = response.path.relative_to(folder).as_posix()
                if not archive.endswith(".zip") or not storage.asset_path(folder, archive).is_file():
                    raise ValueError("Invalid gallery archive")
                result, code = {"archive": archive, "filename": response.filename}, 200
            elif task.action in _FILES:
                fmt = values.get("fmt", "pdf")
                if not isinstance(response, Response) or response.media_type != _MIME[fmt]:
                    raise ValueError("Unexpected document type")
                path = _export_path(task, fmt)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as output:
                    output.write(response.body)
                storage.mirror(db, db.get(Video, task.video_id), "exports", path.name, path)
                result, code = {"format": fmt, "bytes": len(response.body)}, 200
                if task.action != _PDF:
                    result["filename"] = response.headers["content-disposition"].split('filename="', 1)[1].rstrip('"')
            else:
                result, code = jsonable_encoder(response), 200
        except HTTPException as exc:
            db.rollback()
            result, code = {"detail": exc.detail}, exc.status_code
        except Exception as exc:
            db.rollback()
            log.exception('{"event":"learning_error","error":"%s"}', type(exc).__name__, exc_info=False)
            result, code = {"detail": "Study request failed. Please retry."}, 500
        # Never replay a potentially billable model call after a crash.
        keep_file = False
        try:
            changed = db.execute(update(Task).where(*_owned(task_id, int(time.time()))).values(
                status="completed" if code == 200 else "failed", active_key=None, arguments={},
                http_status=code, result=result, expires=int(time.time()) + _RESULT_TTL, lease_until=None,
            ).execution_options(synchronize_session=False)).rowcount
            if changed:
                # A dropped acknowledgement can still mean a committed result.
                # Retain the private file for the expiry sweep on uncertain commit.
                keep_file = code == 200
                Session.commit(db)
        finally:
            if path and not keep_file:
                path.unlink(missing_ok=True)


def expire_tasks():
    now = int(time.time())
    with SessionLocal() as db:
        # A dead worker may have contacted a paid model. Fail closed and let
        # the owner decide whether to resubmit instead of replaying the call.
        db.execute(update(Task).where(Task.status == "running", or_(
            Task.lease_until.is_(None), Task.lease_until <= now, Task.expires <= now
        )).values(status="failed", active_key=None, arguments={}, lease_until=None, http_status=503,
                  expires=now + _RESULT_TTL, result={"detail": "Study worker interrupted. Retry the request."}))
        expired = db.scalars(select(Task).where(Task.expires <= now).limit(100)).all()
        for task in expired:
            if task.action in _FILES:
                # After a crash neither the task result nor its arguments are
                # guaranteed to contain the extension. Only inspect this task.
                for fmt in _MIME:
                    path = _export_path(task, fmt)
                    path.unlink(missing_ok=True)
                if task.http_status == 200:
                    path = _export_path(task, task.result["format"])
                    storage.retire_export(db, db.get(Video, task.video_id), path.name)
            db.delete(task)
        db.commit()
