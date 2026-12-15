"""Idempotent additive migrations for existing SQLite and PostgreSQL databases."""

from sqlalchemy import inspect


def upgrade(connection):
    columns = {c["name"] for c in inspect(connection).get_columns("slides")}
    for name, definition in {
        "ocr_text": "TEXT",
        "content_hash": "VARCHAR(64)",
        "section_start": "FLOAT",
        "included": "BOOLEAN NOT NULL DEFAULT TRUE",
    }.items():
        if name not in columns:
            connection.exec_driver_sql(f"ALTER TABLE slides ADD COLUMN {name} {definition}")

    if inspect(connection).has_table("videos"):
        fields = {c["name"] for c in inspect(connection).get_columns("videos")}
        for name, definition in {"stage": "VARCHAR(40)", "progress": "FLOAT"}.items():
            if name not in fields:
                connection.exec_driver_sql(f"ALTER TABLE videos ADD COLUMN {name} {definition}")

    if inspect(connection).has_table("translations"):
        fields = {c["name"] for c in inspect(connection).get_columns("translations")}
        if "stale" not in fields:
            connection.exec_driver_sql("ALTER TABLE translations ADD COLUMN stale BOOLEAN NOT NULL DEFAULT FALSE")
