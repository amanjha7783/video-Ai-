"""Compare trusted local RAG revisions against one rolled-back synthetic PG fixture."""

import argparse
import importlib.util
import json
import math
import os
import random
import uuid
from pathlib import Path
from statistics import median
from time import perf_counter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, required=True, help="Trusted baseline rag.py from your checkout"
    )
    args = parser.parse_args()
    os.environ.update(
        ENVIRONMENT="test",
        DATABASE_URL="sqlite://",
        RERANKER_MODEL="",
        EMBEDDING_DIMENSIONS="384",
        MIN_SEMANTIC_SCORE="0.28",
        HF_HUB_OFFLINE="1",
    )
    from sqlalchemy import inspect, text
    from sqlalchemy.orm import Session

    from app.database import build_engine, create_schema, lock_schema
    from app.models import TranscriptChunk, User, Video
    from app.services import rag

    spec = importlib.util.spec_from_file_location("baseline_rag", args.baseline)
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    db = build_engine(os.environ["VM_TEST_POSTGRES_URL"])
    if db.dialect.name != "postgresql":
        parser.error("Use a disposable PostgreSQL database")
    rng = random.Random(934)
    vectors = []
    for _ in range(1000):
        vector = [rng.gauss(0, 1) for _ in range(384)]
        norm = math.sqrt(sum(x * x for x in vector))
        vectors.append([x / norm for x in vector])

    def encode(values):
        return [vectors[427] for _ in values]

    rag.embed_texts = baseline.embed_texts = encode
    with db.connect() as conn:  # No outer commit: private schema and all test rows roll back on exit.
        lock_schema(conn)
        schema = "vm_bench_" + uuid.uuid4().hex
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}, public")
        if inspect(conn).get_table_names():
            raise RuntimeError("Use an empty, disposable PostgreSQL database")
        create_schema(conn)
        with Session(conn) as session:
            session.add(User(id="u", email="bench@example.org", password_hash="synthetic"))
            session.add(Video(id="v", user_id="u", source_type="upload", title="Synthetic lesson"))
            session.flush()
            session.execute(
                TranscriptChunk.__table__.insert(),
                [
                    {
                        "video_id": "v",
                        "chunk_index": i,
                        "text": f"गणित lesson number {i} linear algebra",
                        "start": i * 10,
                        "end": i * 10 + 8,
                        "embedding": vector,
                    }
                    for i, vector in enumerate(vectors)
                ],
            )
            session.commit()
        conn.exec_driver_sql("ANALYZE transcript_chunks")
        explain = (
            conn.execute(
                text(
                    "EXPLAIN SELECT id, embedding <=> CAST(:q AS vector) AS distance FROM transcript_chunks "
                    "WHERE video_id='v' ORDER BY distance LIMIT 30"
                ),
                {"q": json.dumps(vectors[427])},
            )
            .scalars()
            .all()
        )
        modules = [baseline, rag]
        times = {"baseline": [], "current": []}
        for sample in range(8):
            for module in modules:
                with Session(conn) as session:
                    start = perf_counter()
                    results = module.retrieve(session, "v", "unnamed", top_k=5)
                    elapsed = (perf_counter() - start) * 1000
                    if [item["start"] for item in results] != [4270]:
                        raise RuntimeError("Unexpected citation; do not compare timings")
                    if sample:
                        times["current" if module is rag else "baseline"].append(elapsed)
            modules.reverse()
        print(
            json.dumps(
                {
                    "median_ms": {k: round(median(v), 2) for k, v in times.items()},
                    "n": 7,
                    "warmups": 1,
                    "matched_source_start": 4270,
                    "hnsw_in_explain": any("ix_transcript_chunks_cosine" in line for line in explain),
                    "postgres": conn.exec_driver_sql("SHOW server_version").scalar_one(),
                    "pgvector": conn.exec_driver_sql(
                        "SELECT extversion FROM pg_extension WHERE extname='vector'"
                    ).scalar_one(),
                },
                indent=2,
            )
        )
    db.dispose()


if __name__ == "__main__":
    main()
