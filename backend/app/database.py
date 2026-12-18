"""SQLAlchemy engines and the serialized, transactional schema bootstrap."""

from collections.abc import Iterator

from sqlalchemy import Connection, Engine, create_engine, event, make_url, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from app.core.config import settings


def build_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    common = {"pool_pre_ping": True, "hide_parameters": True}
    if url.get_backend_name() == "sqlite":
        db = create_engine(url, connect_args={"check_same_thread": False}, **common)

        @event.listens_for(db, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")

        return db
    if url.drivername != "postgresql+psycopg":
        raise ValueError("Use SQLite or PostgreSQL with psycopg 3")
    return create_engine(
        url,
        # Named prepared statements are not portable across transaction poolers.
        connect_args={"prepare_threshold": None, "connect_timeout": settings.db_pool_timeout_seconds},
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_seconds,
        pool_recycle=1800,
        **common,
    )


engine = build_engine(settings.database_url)
SessionLocal = sessionmaker(autoflush=False, bind=engine)
Base = declarative_base()
DATA_API_ROLES = ("anon", "authenticated")


def _check_search_path(connection: Connection) -> None:
    """Unqualified ORM operations must not fall through to tables in another schema."""
    from app.migrations import LEDGER

    shadowed = connection.scalar(
        text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relname = ANY(CAST(:relations AS text[])) AND pg_table_is_visible(c.oid)
                  AND n.nspname <> current_schema()
            )
        """),
        {"relations": [*Base.metadata.tables, LEDGER]},
    )
    if shadowed:
        raise RuntimeError("Another schema contains visible VideoMind tables; isolate the role search_path")


def _check_data_api_grants(connection: Connection) -> None:
    """SQLAlchemy authenticates users itself. No Supabase Data API grant is needed."""
    from app.migrations import LEDGER

    exposed = connection.scalar(
        text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_class c CROSS JOIN pg_roles r
                WHERE c.relname = ANY(CAST(:relations AS text[])) AND pg_table_is_visible(c.oid)
                  AND r.rolname = ANY(CAST(:roles AS text[]))
                  AND has_schema_privilege(r.oid, c.relnamespace, 'USAGE')
                  AND (has_table_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                       OR has_any_column_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE'))
            )
        """),
        {"relations": [*Base.metadata.tables, LEDGER], "roles": list(DATA_API_ROLES)},
    )
    if exposed:
        raise RuntimeError(
            "VideoMind tables have Data API grants; use a private schema without client grants"
        )


def lock_schema(connection: Connection) -> None:
    """Serialize concurrent API and worker starts until the transaction ends."""
    if connection.dialect.name == "sqlite":
        # sqlite3 legacy transaction control doesn't begin a transaction for DDL.
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(54372836017359)")


def create_schema(connection: Connection) -> None:
    """Caller holds lock_schema in a transaction. Shared by startup and import."""
    from app import models  # noqa: F401 -- registers ORM tables
    from app.migrations import upgrade

    if connection.dialect.name == "postgresql":
        _check_search_path(connection)
        if not connection.exec_driver_sql(
            "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector')"
        ).scalar_one():
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        if not connection.exec_driver_sql("SELECT to_regtype('vector') IS NOT NULL").scalar_one():
            raise RuntimeError("Add the pgvector extension schema to the database role search_path")
    Base.metadata.create_all(bind=connection)
    upgrade(connection)
    if connection.dialect.name == "postgresql":
        _check_data_api_grants(connection)


def init_db(bind: Engine | None = None) -> None:
    with (bind or engine).begin() as connection:
        lock_schema(connection)
        create_schema(connection)


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db
