"""Non-destructive SQLite snapshot rehearsal or import into an empty database/schema."""

import argparse
import hashlib
import math
import os
import re
import sqlite3
import struct
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    JSON,
    Connection,
    Engine,
    Table,
    create_engine,
    func,
    inspect,
    null,
    select,
    text,
    tuple_,
)
from sqlalchemy.exc import SQLAlchemyError

from app import models
from app.core.config import settings
from app.database import Base, build_engine, create_schema, lock_schema
from app.migrations import LEDGER, STEPS


class MigrationError(Exception):
    """Public diagnostics contain schema identifiers, never row contents or URLs."""


def _check_snapshot(source: Connection) -> set[str]:
    if source.exec_driver_sql("PRAGMA quick_check").scalars().all() != ["ok"]:
        raise MigrationError("Snapshot integrity check failed")
    if source.exec_driver_sql("PRAGMA foreign_key_check").first():
        raise MigrationError("Snapshot contains orphaned references")
    tables = set(inspect(source).get_table_names())
    if not {"users", "videos"} <= tables or tables - set(Base.metadata.tables) - {LEDGER}:
        raise MigrationError("Snapshot is not a recognized VideoMind schema; check for unknown tables")
    if LEDGER in tables:
        applied = set(source.exec_driver_sql(f"SELECT version FROM {LEDGER}").scalars())
        if applied != set(range(1, len(applied) + 1)) or len(applied) > len(STEPS):
            raise MigrationError("Snapshot requires another application release")
    if "local_cleanup" in tables and source.scalar(select(models.LocalCleanup.video_id).limit(1)):
        raise MigrationError("Drain local cleanup before copying the snapshot")
    # Foreign keys alone cannot detect a valid user attached to a different
    # user's video. Do not import ambiguous ownership into a shared service.
    videos = models.Video.__table__
    for name in ("users", "videos", "learning_tasks"):
        if name in tables:
            for value in source.scalars(select(Base.metadata.tables[name].c.id)):
                if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", value):
                    raise MigrationError(f"Unsafe asset owner or identifier in {name}")
    if {"processing_jobs", "slide_extraction_jobs"} <= tables:
        media, board = models.ProcessingJob, models.SlideExtractionJob
        mismatch = select(media.video_id).join(board, board.id == media.slide_job_id).where(
            media.video_id != board.video_id
        )
        if source.execute(mismatch.limit(1)).first():
            raise MigrationError("Processing job points to a different lecture's gallery")
    for name in ("chat_messages", "slides", "slide_extraction_jobs", "learning_tasks", "stored_objects"):
        if name not in tables:
            continue
        child = Base.metadata.tables[name]
        mismatch = (
            select(child.c.video_id)
            .join(videos, child.c.video_id == videos.c.id)
            .where(child.c.user_id != videos.c.user_id)
        )
        if source.execute(mismatch.limit(1)).first():
            raise MigrationError(f"Owner mismatch in {name}")
    if "stored_objects" in tables:
        obj = models.StoredObject
        for key, owner, vid in source.execute(select(obj.key, obj.user_id, obj.video_id)):
            if key.split("/")[:2] != [owner, vid]:
                raise MigrationError("Storage key does not belong to its owner and video")
    return tables


def _asset_hash(root: Path, relative: Path) -> tuple[int, bytes]:
    path = root / relative
    if path.resolve() != path or not path.is_file():
        raise MigrationError("A referenced asset is missing or uses a filesystem link")
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if not size:
            raise MigrationError("A referenced asset is empty")
        return size, hashlib.file_digest(stream, "sha256").digest()


def _check_assets(
    source: Connection, tables: set[str], root: Path | None, replica: Path | None
) -> tuple[int, dict[str, int]]:
    """Validate names even on a metadata-only migration. Read only referenced originals."""
    if replica and not root:
        raise MigrationError("--replica-root requires --assets-root")
    if root:
        root = root.resolve(strict=True)
    if replica:
        replica = replica.resolve(strict=True)
        if replica == root:
            raise MigrationError("Replica must be separate from the source volume")
    checked = 0
    missing_sizes: dict[str, int] = {}

    def verify(*parts: str) -> tuple[int, bytes] | None:
        nonlocal checked
        if not all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", part) for part in parts):
            raise MigrationError("Unsafe asset name in snapshot")
        if root is None:
            return None
        relative = Path(*parts)
        expected = _asset_hash(root, relative)
        if replica and _asset_hash(replica, relative) != expected:
            raise MigrationError("Replica differs from the original asset")
        checked += 1
        return expected

    videos = models.Video.__table__
    fields = {c["name"] for c in inspect(source).get_columns("videos")}
    if "media_filename" in fields:
        media = select(
            videos.c.id,
            videos.c.media_filename,
            *(videos.c[k] for k in ("size_bytes", "content_sha256") if k in fields),
        ).where(videos.c.media_filename.is_not(None))
        for row in source.execute(media).mappings():
            if Path(row["media_filename"]).stem != row["id"]:
                raise MigrationError("Media filename does not match its lecture")
            measured = verify("uploads", row["media_filename"])
            if measured:
                size, digest = measured
                if row.get("size_bytes") is None:
                    missing_sizes[row["id"]] = size
                elif row["size_bytes"] != size:
                    raise MigrationError("Media size differs from the snapshot")
                if row.get("content_sha256") and row["content_sha256"] != digest.hex():
                    raise MigrationError("Media digest differs from the snapshot")
    if "slides" in tables:
        slide = models.Slide
        filenames = select(slide.user_id, slide.video_id, slide.image_filename, slide.thumbnail_filename)
        for user, vid, image, thumb in source.execute(filenames):
            verify("slides", user, vid, *image.split("/"))
            if thumb is not None:
                verify("slides", user, vid, *thumb.split("/"))
    if "slide_extraction_jobs" in tables:
        job = models.SlideExtractionJob
        for pdf, archive in source.execute(select(job.pdf_filename, job.zip_filename)):
            # Historical runs can legitimately have been superseded and cleaned.
            for name in (pdf, archive):
                if name and not all(
                    re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", part) for part in name.split("/")
                ):
                    raise MigrationError("Unsafe archive name in snapshot")
    return checked, missing_sizes


def _normalize(row):
    values = dict(row)
    for name, value in values.items():
        if isinstance(value, datetime):
            values[name] = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        elif name == "embedding":
            try:
                if len(value) != settings.embedding_dimensions or not all(math.isfinite(v) for v in value):
                    raise ValueError
                # The PG vector type stores float32, SQLite stores JSON numbers.
                values[name] = struct.pack(f"!{len(value)}f", *value)
            except (TypeError, ValueError, OverflowError, struct.error) as exc:
                raise MigrationError(
                    "Invalid vector values or dimension; verify the embedding model before import"
                ) from exc
    return values


def _copy_table(source: Connection, target: Connection | None, table: Table) -> int:
    fields = {c["name"] for c in inspect(source).get_columns(table.name)}
    required = {c.name for c in table.c if not c.nullable and c.server_default is None}
    if fields - set(table.c.keys()) or required - fields:
        raise MigrationError(f"Unrecognized columns in {table.name}; no fields will be discarded")
    columns = [c for c in table.c if c.name in fields]
    keys = list(table.primary_key.columns)
    json_columns = [c.name for c in columns if c.nullable and isinstance(c.type, JSON)]
    # SQL NULL and a JSON document containing null both deserialize to None.
    projection = select(*columns, *(table.c[k].is_(None).label("null_" + k) for k in json_columns))

    def keyed(rows):
        return {tuple(row[k.name] for k in keys): _normalize(row) for row in rows}

    total = 0
    for batch in source.execute(projection).mappings().partitions(100):
        expected = keyed(batch)
        total += len(batch)
        if target is None:
            continue
        payload = []
        for row in batch:
            values = dict(row)
            for k in json_columns:
                sql_null = values.pop("null_" + k)
                if values[k] is None:
                    values[k] = null() if sql_null else JSON.NULL
            for k, v in values.items():
                if isinstance(v, datetime) and not v.tzinfo:
                    values[k] = v.replace(tzinfo=UTC)
            payload.append(values)
        target.execute(table.insert(), payload)
        actual = target.execute(projection.where(tuple_(*keys).in_(list(expected)))).mappings()
        if keyed(actual) != expected:
            raise MigrationError(f"Row verification failed for {table.name}")

    if target is not None:
        if target.scalar(select(func.count()).select_from(table)) != total:
            raise MigrationError(f"Count verification failed for {table.name}")
        serial = table.autoincrement_column
        if total and serial is not None and target.dialect.name == "postgresql":
            target.execute(
                text("SELECT setval(pg_get_serial_sequence(:relation, :column), :highest, true)"),
                {
                    "relation": table.name,
                    "column": serial.name,
                    "highest": target.scalar(select(func.max(serial))),
                },
            )
    return total


def copy_snapshot(
    snapshot: Path,
    destination: Engine | None = None,
    *,
    assets_root: Path | None = None,
    replica_root: Path | None = None,
) -> dict[str, int]:
    """Read a consistent SQLite snapshot; never migrate the source in place."""
    uri = snapshot.resolve(strict=True).as_uri() + "?mode=ro"
    reader = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), hide_parameters=True)
    try:
        with reader.connect() as source:
            source.exec_driver_sql("BEGIN")
            tables = _check_snapshot(source)
            checked, missing_sizes = _check_assets(source, tables, assets_root, replica_root)
            with destination.begin() if destination is not None else nullcontext() as target:
                if target is not None:
                    lock_schema(target)
                    if inspect(target).get_table_names():
                        raise MigrationError(
                            "Destination must be empty; choose a new database or private schema"
                        )
                    create_schema(target)
                counts = {
                    table.name: _copy_table(source, target, table)
                    for table in Base.metadata.sorted_tables
                    if table.name in tables and table.name != "worker_pulses"
                }
                if assets_root:
                    counts["verified_files"] = checked
                    counts["measured_legacy_uploads"] = len(missing_sizes)
                if target is not None:
                    video = models.Video.__table__
                    for vid, size in missing_sizes.items():
                        # Backfill only missing quota metadata; preserve timestamps and
                        # leave legacy duplicate files intact, without assigning hashes.
                        changed = target.execute(
                            video.update()
                            .where(video.c.id == vid, video.c.size_bytes.is_(None))
                            .values(size_bytes=size, updated_at=video.c.updated_at)
                        )
                        if changed.rowcount != 1:
                            raise MigrationError("Failed to backfill a measured legacy upload")
                return counts
    finally:
        reader.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Path to a consistent SQLite backup")
    parser.add_argument("--assets-root", type=Path, help="Verify uploads/ and slides/ in this source volume")
    parser.add_argument("--replica-root", type=Path, help="Also verify the copied volume against the source")
    parser.add_argument("--apply", action="store_true", help="Write to the empty MIGRATION_TARGET_URL")
    args = parser.parse_args()
    destination = None
    try:
        if args.apply:
            if not os.environ.get("MIGRATION_TARGET_URL"):
                raise MigrationError("Set MIGRATION_TARGET_URL before using --apply")
            destination = build_engine(os.environ["MIGRATION_TARGET_URL"])
        counts = copy_snapshot(
            args.source, destination, assets_root=args.assets_root, replica_root=args.replica_root
        )
    except MigrationError as exc:
        parser.exit(1, f"Migration stopped: {exc}\n")
    except (
        SQLAlchemyError,
        sqlite3.Error,
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        OverflowError,
    ) as exc:
        parser.exit(
            1, f"Migration stopped ({type(exc).__name__}). Check schema, permissions and connectivity.\n"
        )
    finally:
        if destination is not None:
            destination.dispose()
    print("Committed and verified" if args.apply else "Read-only validation; no destination opened")
    if not args.assets_root:
        print("Database only; media and board files were NOT checked.")
    for table, count in counts.items():
        print(f"{table}: {count}")


if __name__ == "__main__":
    main()
