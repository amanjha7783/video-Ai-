"""Separate media and inference process: python -m app.worker."""

import logging
import signal
import threading
import time

from app.database import init_db
from app.jobs import resume_jobs, start_pool
from app.main import validate_runtime

log = logging.getLogger("app.worker")


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("app").setLevel(logging.INFO)
    validate_runtime()
    init_db()
    resume_jobs()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    workers = start_pool(stop)
    log.info('{"event":"worker_ready","concurrency":%d}', len(workers) - 1)
    stop.wait()
    deadline = time.monotonic() + 10
    for worker in workers:
        worker.join(timeout=max(0, deadline - time.monotonic()))
    log.info('{"event":"worker_stopped","unfinished_threads":%d}', sum(w.is_alive() for w in workers))


if __name__ == "__main__":
    main()
