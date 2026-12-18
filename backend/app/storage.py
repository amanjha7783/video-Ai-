"""Private, immutable asset mirror. Local originals remain authoritative for FFmpeg."""

from __future__ import annotations

import logging
import mimetypes
import re
import shutil
import time
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlsplit

import httpx
from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import Update

from app.core.config import settings
from app.database import SessionLocal
from app.models import LocalCleanup, StoredObject, Video

log = logging.getLogger(__name__)


class ObjectStore(Protocol):
    def verify_private(self) -> None: ...
    def put(self, key: str, path: Path) -> None: ...
    def download(self, key: str, output: BinaryIO, limit: int) -> int: ...
    def sign(self, key: str, *, upload: bool = False) -> str: ...
    def remove(self, key: str) -> None: ...


class StorageError(RuntimeError):
    pass


def asset_path(root: Path, name: str) -> Path:
    """Only server-generated relative names under a trusted storage root."""
    path = root.resolve() / _check(name)
    if path.resolve() != path:
        raise StorageError("Invalid asset location.")
    return path


def queue_cleanup(db: Session, video: Video, *, gallery_only: bool = False) -> None:
    # Persist only identifiers. A compromised row must never select a directory
    # outside the configured roots or another video's upload.
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,36}", v) for v in (video.user_id, video.id)):
        raise StorageError("Invalid video identity.")
    name = None if gallery_only else video.media_filename
    if name and ("/" in _check(name) or Path(name).stem != video.id):
        raise StorageError("Unexpected media owner.")
    db.add(LocalCleanup(video_id=video.id, user_id=video.user_id, gallery_only=gallery_only,
                        media_filename=name, due=int(time.time())))


def clean_local(video_id: str | None = None) -> bool:
    """Idempotent after a crash. Block new gallery work until this row is gone."""
    from app.services.slide_pipeline import SLIDES_DIR, UPLOADS_DIR

    now = int(time.time())
    with SessionLocal.begin() as db:
        if video_id is None:
            video_id = db.scalar(select(LocalCleanup.video_id).where(
                LocalCleanup.due <= now).order_by(LocalCleanup.due).limit(1))
        if not video_id or not db.execute(update(LocalCleanup).where(
            LocalCleanup.video_id == video_id, LocalCleanup.due <= now
        ).values(attempts=LocalCleanup.attempts + 1)).rowcount:
            return False
        row = db.get(LocalCleanup, video_id)
        try:
            if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,36}", v) for v in (row.user_id, video_id)):
                raise StorageError("Invalid cleanup identity.")
            if not row.gallery_only:
                if db.get(Video, video_id):
                    raise StorageError("Refusing to remove active video.")
                if row.media_filename:
                    if "/" in row.media_filename or Path(row.media_filename).stem != video_id:
                        raise StorageError("Invalid media name.")
                    asset_path(UPLOADS_DIR, row.media_filename).unlink(missing_ok=True)
                asset_path(UPLOADS_DIR, f"{video_id}.audio.mp3").unlink(missing_ok=True)
            gallery = asset_path(SLIDES_DIR, f"{row.user_id}/{video_id}")
            if gallery.exists():
                shutil.rmtree(gallery)
        except (OSError, StorageError):
            row.due = now + min(3600, 5 * 2 ** min(row.attempts, 10))
            log.warning('{"event":"local_cleanup_retry"}')
        else:
            db.delete(row)
        return True


def _check(key: str) -> str:
    if not all(re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", part) for part in key.split("/")):
        raise StorageError("Invalid storage key.")
    return key


class SupabaseStore:
    def __init__(self) -> None:
        origin = settings.supabase_url.rstrip("/")
        parsed = urlsplit(origin)
        secret = settings.supabase_service_role_key.get_secret_value()
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or parsed.path
            or not secret
            or not re.fullmatch(r"[A-Za-z0-9_-]+", settings.supabase_bucket)
        ):
            raise StorageError("Configure a secure Supabase origin, private bucket and server key.")
        self.url = origin + "/storage/v1"
        self.name = settings.supabase_bucket
        self.headers = {"apikey": secret}
        if not secret.startswith("sb_secret_"):
            self.headers["Authorization"] = "Bearer " + secret

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            headers = {**self.headers, **kwargs.pop("headers", {})}
            response = httpx.request(method, self.url + path, headers=headers, timeout=60, **kwargs)
            if method == "DELETE" and response.status_code == 404:
                return response
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            raise StorageError("Private storage is unavailable.") from exc

    @staticmethod
    def _metadata(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise StorageError("Malformed storage response.") from exc
        if not isinstance(data, dict):
            raise StorageError("Malformed storage response.")
        return data

    def verify_private(self) -> None:
        info = self._metadata(self._request("GET", "/bucket/" + self.name))
        if info.get("public") is not False:
            raise StorageError("Refusing to use a public bucket.")

    def put(self, key: str, path: Path) -> None:
        size = path.stat().st_size
        if size > settings.supabase_max_object_mb * 1024**2:
            raise StorageError("Object exceeds the configured bucket limit.")
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as data:
            self._request(
                "POST",
                f"/object/{self.name}/{_check(key)}",
                content=data,
                headers={"Content-Type": mime, "Content-Length": str(size), "x-upsert": "true"},
            )

    def download(self, key: str, output: BinaryIO, limit: int) -> int:
        total = 0
        try:
            with httpx.stream(
                "GET",
                f"{self.url}/object/authenticated/{self.name}/{_check(key)}",
                headers=self.headers,
                timeout=60,
            ) as response:
                response.raise_for_status()
                for block in response.iter_raw(1024 * 512):
                    total += len(block)
                    if total > limit:
                        raise StorageError("Object exceeds the reserved size.")
                    output.write(block)
        except httpx.HTTPError as exc:
            raise StorageError("Could not read the private object.") from exc
        return total

    def sign(self, key: str, *, upload: bool = False) -> str:
        op = "upload/sign" if upload else "sign"
        path = f"/object/{op}/{self.name}/{_check(key)}"
        response = self._metadata(self._request("POST", path, json={} if upload else {"expiresIn": 120}))
        relative = response.get("url" if upload else "signedURL", "")
        if not isinstance(relative, str) or not re.fullmatch(
            re.escape(path) + r"\?token=[A-Za-z0-9_.-]+", relative
        ):
            raise StorageError("Unexpected storage signature response.")
        return self.url + relative

    def remove(self, key: str) -> None:
        self._request("DELETE", f"/object/{self.name}", json={"prefixes": [_check(key)]})


def bucket() -> ObjectStore:
    if settings.storage_backend != "supabase":
        raise StorageError("Private cloud storage is disabled.")
    return SupabaseStore()


def object_key(video: Video, kind: str, name: str) -> str:
    return _check(f"{video.user_id}/{video.id}/{kind}/{name}")


def mirror(db: Session, video: Video, kind: str, name: str, path: Path) -> None:
    if settings.storage_backend != "supabase":
        return
    size = path.stat().st_size
    key = object_key(video, kind, name)
    state = "upload" if size <= settings.supabase_max_object_mb * 1024**2 else "local_only"
    db.add(
        StoredObject(
            key=key,
            video_id=video.id,
            user_id=video.user_id,
            state=state,
            size_bytes=size,
            due=int(time.time()),
        )
    )


def retire(db: Session, video: Video, *, boards_only: bool = False) -> None:
    """Queue deletion in the caller's transaction, including derived documents."""
    stmt = _owned_objects(video)
    if boards_only:
        stmt = stmt.where(
            or_(
                *(
                    StoredObject.key.startswith(f"{video.user_id}/{video.id}/{kind}/", autoescape=True)
                    for kind in ("boards", "exports")
                )
            )
        )
    db.execute(stmt)


def retire_export(db: Session, video: Video, name: str) -> None:
    db.execute(_owned_objects(video).where(StoredObject.key == object_key(video, "exports", name)))


def _owned_objects(video: Video) -> Update:
    stmt = update(StoredObject).where(
        StoredObject.video_id == video.id,
        StoredObject.user_id == video.user_id,
        StoredObject.state.in_(("upload", "available", "local_only")),
    )
    # Do not let cleanup overtake a PUT in progress. A crashed worker's lease
    # expires, so the tombstone will still be picked up without intervention.
    now = int(time.time())
    due = case((StoredObject.state == "upload", StoredObject.due), else_=now)
    return stmt.values(state="delete", due=due, attempts=0)


def _local_path(key: str) -> Path:
    from app.services.slide_pipeline import SLIDES_DIR, UPLOADS_DIR

    parts = _check(key).split("/", 3)
    if len(parts) != 4:
        raise StorageError("Invalid storage key.")
    user, vid, role, name = parts
    if role == "media" and "/" not in name and Path(name).stem == vid:
        base, relative = UPLOADS_DIR, Path(name)
    elif role == "boards":
        base, relative = SLIDES_DIR, Path(user, vid, name)
    elif role == "exports" and "/" not in name:
        base, relative = SLIDES_DIR, Path(user, vid, "exports", name)
    else:
        raise StorageError("Unknown asset type or media owner.")
    path = base.resolve() / relative
    if path.resolve() != path:
        raise StorageError("Asset paths must not traverse links.")
    return path


def sync_one() -> bool:
    """Idempotent remote operations. Claim by moving the next work time into the future."""
    if settings.storage_backend != "supabase":
        return False
    now = int(time.time())
    with SessionLocal() as db:
        due = (StoredObject.due <= now, StoredObject.state.in_(("upload", "delete", "ticket", "spent")))
        row = db.scalar(select(StoredObject).where(*due).order_by(StoredObject.due).limit(1))
        if not row:
            return False
        key, state, attempt = row.key, row.state, row.attempts
        owner, vid, size = row.user_id, row.video_id, row.size_bytes
        # A ticket's due time is also its admission deadline. Never turn an
        # expired ticket back into a valid reservation while leasing cleanup.
        claimed = "spent" if state == "ticket" else state
        if not db.execute(
            update(StoredObject)
            .where(
                StoredObject.key == key, StoredObject.state == state, StoredObject.attempts == attempt, *due
            )
            .values(state=claimed, due=now + 900, attempts=attempt + 1)
        ).rowcount:
            return False
        db.commit()
        matches = (
            StoredObject.key == key,
            StoredObject.state == claimed,
            StoredObject.attempts == attempt + 1,
        )
        try:
            if _check(key).split("/")[:2] != [owner, vid]:
                raise StorageError("Wrong object owner.")
            store = bucket()
            if state == "upload":
                source = _local_path(key)
                if source.stat().st_size != size:
                    raise StorageError("Local asset changed after admission.")
                store.put(key, source)
                applied = db.execute(update(StoredObject).where(*matches).values(state="available")).rowcount
                if (
                    not applied
                    and db.scalar(select(StoredObject.state).where(StoredObject.key == key)) is None
                ):
                    # A very slow PUT outlived both its lease and deletion.
                    # Persist another cleanup attempt instead of losing the key
                    # if the provider is now unavailable.
                    db.add(
                        StoredObject(
                            key=key, user_id=owner, video_id=vid, size_bytes=size, state="delete", due=now
                        )
                    )
            else:
                store.remove(key)
                db.execute(delete(StoredObject).where(*matches))
        except (OSError, StorageError):
            log.warning('{"event":"storage_sync_retry"}')
            db.execute(
                update(StoredObject).where(*matches).values(due=now + min(3600, 15 * 2 ** min(attempt, 8)))
            )
        db.commit()
        return True
