"""Ordered, additive migrations. Never renumber an applied step."""

from sqlalchemy import Connection, inspect, text

from app.core.config import settings

LEDGER = "videomind_schema_versions"


def _add_columns(connection: Connection, table: str, definitions: dict[str, str]) -> None:
    inspector = inspect(connection)
    if not inspector.has_table(table):
        return
    existing = {c["name"] for c in inspector.get_columns(table)}
    for name, definition in definitions.items():
        if name not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _legacy(connection: Connection) -> None:
    _add_columns(
        connection,
        "slides",
        {
            "ocr_text": "TEXT",
            "content_hash": "VARCHAR(64)",
            "section_start": "FLOAT",
            "included": "BOOLEAN NOT NULL DEFAULT TRUE",
        },
    )
    _add_columns(connection, "videos", {"stage": "VARCHAR(40)", "progress": "FLOAT"})
    _add_columns(connection, "translations", {"stale": "BOOLEAN NOT NULL DEFAULT FALSE"})


def _provenance(connection: Connection) -> None:
    _add_columns(
        connection,
        "videos",
        {
            "content_sha256": "VARCHAR(64)",
            "size_bytes": "BIGINT",
            "original_segments": "JSON",
        },
    )
    _add_columns(connection, "transcript_segments", {"confidence": "FLOAT", "words": "JSON"})


def _lookups(connection: Connection) -> None:
    # Only identifiers from this static registry are interpolated into DDL.
    indexes = [
        ("videos", "user_id, content_sha256", True),
        ("videos", "user_id, created_at", False),
        ("transcript_segments", "video_id, segment_index", False),
        ("transcript_chunks", "video_id, chunk_index", False),
        ("chat_messages", "video_id, user_id, created_at", False),
        ("slides", "video_id, slide_index", False),
        ("slide_extraction_jobs", "video_id, created_at", False),
        ("processing_jobs", "status, available_at", False),
        ("processing_jobs", "status, lease_until", False),
        ("stored_objects", "state, due", False),
        ("learning_tasks", "status, created", False),
        ("learning_tasks", "user_id, status", False),
        ("translations", "video_id, language", False),
        ("chapters", "video_id, start", False),
    ]
    inspector = inspect(connection)
    for table, columns, unique in indexes:
        if not inspector.has_table(table):
            continue
        if not set(columns.split(", ")).issubset(c["name"] for c in inspector.get_columns(table)):
            continue  # Allow upgrading partial legacy fixtures.
        index_name = f"ix_{table}_{columns.replace(', ', '_')}"
        kind = "UNIQUE " if unique else ""
        connection.exec_driver_sql(f"CREATE {kind}INDEX IF NOT EXISTS {index_name} ON {table} ({columns})")


def _vector_indexes(connection: Connection) -> None:
    if connection.dialect.name != "postgresql":
        return
    if not connection.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM pg_am WHERE amname='hnsw')").scalar_one():
        raise RuntimeError("Upgrade pgvector to 0.5 or later for HNSW support")
    if settings.embedding_dimensions <= 2000:
        for table in ("transcript_chunks", "board_vectors"):
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table}_cosine ON {table} USING hnsw (embedding vector_cosine_ops)"
            )


def _learning_lease(connection: Connection) -> None:
    _add_columns(connection, "learning_tasks", {"lease_until": "BIGINT"})
    if inspect(connection).has_table("learning_tasks"):
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_learning_tasks_status_lease_until "
            "ON learning_tasks (status, lease_until)"
        )


def _storage_reservations(connection: Connection) -> None:
    # create_schema creates note_edits, local_cleanup and worker_pulses before
    # this step. Old binaries must reject the ledger after deletion semantics change.
    if inspect(connection).has_table("stored_objects"):
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_stored_objects_user_id_state "
            "ON stored_objects (user_id, state)"
        )


STEPS = (_legacy, _provenance, _lookups, _vector_indexes, _learning_lease, _storage_reservations)


def upgrade(connection: Connection) -> None:
    """Run with the schema lock held; each version and its DDL commit together."""
    connection.exec_driver_sql(
        f"CREATE TABLE IF NOT EXISTS {LEDGER} ("
        "version INTEGER PRIMARY KEY, applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    applied = set(connection.exec_driver_sql(f"SELECT version FROM {LEDGER}").scalars())
    if applied != set(range(1, len(applied) + 1)) or len(applied) > len(STEPS):
        raise RuntimeError("Unrecognized migration ledger; use the matching application release")
    for number, step in enumerate(STEPS, 1):
        if number not in applied:
            step(connection)
            connection.execute(text(f"INSERT INTO {LEDGER} (version) VALUES (:version)"), {"version": number})
    if connection.dialect.name == "postgresql":
        for table in ("transcript_chunks", "board_vectors"):
            dim = connection.execute(
                text(
                    "SELECT atttypmod FROM pg_attribute WHERE attrelid=to_regclass(:table) AND attname='embedding'"
                ),
                {"table": table},
            ).scalar_one()
            if dim != settings.embedding_dimensions:
                raise RuntimeError(
                    "Existing vectors differ from EMBEDDING_DIMENSIONS; re-index before switching"
                )


if __name__ == "__main__":
    from app.database import init_db

    init_db()
