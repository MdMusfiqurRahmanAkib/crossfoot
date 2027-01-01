"""Background worker. Start as many as there are cores: python -m crossfoot.worker --processes 4"""

from __future__ import annotations

import argparse
import logging
import multiprocessing as mp
import os
import signal
import socket
import threading
import time

from . import pipeline, queue, store
from .config import settings
from .db import connect, migrate
from .errors import DocumentError

log = logging.getLogger("crossfoot.worker")
MAX_JOB_SECONDS = 1800


class Lease:
    """Keeps the claim on a job alive while it runs. Stops renewing after MAX_JOB_SECONDS, so a
    job stuck in native code is eventually handed to someone else."""

    def __init__(self, job_id: int, worker: str):
        self.job_id, self.worker = job_id, worker
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def _beat(self):
        started = time.monotonic()
        while not self._stop.wait(settings().job_lease_seconds / 3):
            if time.monotonic() - started > MAX_JOB_SECONDS:
                return
            try:
                with connect() as conn:
                    queue.renew(conn, self.job_id, self.worker)
            except Exception:
                log.warning("could not renew lease on job %s", self.job_id, exc_info=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()


def work_once(name: str) -> bool:
    """Claim and run one job. Returns False when there was nothing to do."""
    with connect() as conn:
        job = queue.claim(conn, name)
    if job is None:
        return False

    if job.lost and job.attempts > settings().job_max_attempts:
        _give_up(job, "the worker process died every time it tried this")
        return True
    try:
        with Lease(job.id, name):
            pipeline.run(job)
    except DocumentError as e:
        _give_up(job, e.message, e.code)
    except Exception as e:
        log.exception("job %s (%s) failed on attempt %s", job.id, job.kind, job.attempts)
        reason = f"{type(e).__name__}: {e}"
        if job.attempts >= settings().job_max_attempts:
            _give_up(job, reason)
        else:
            wait = 2 ** (job.attempts - 1) * 2
            with connect() as conn:
                queue.retry_later(conn, job.id, reason, wait)
                if job.document_id:
                    store.event(
                        conn, job.document_id, job.payload.get("run", 1), job.kind, "retry", f"{reason[:300]} (trying again in {wait} s)"
                    )
    else:
        with connect() as conn:
            queue.finish(conn, job.id)
    return True


def _give_up(job: queue.Job, reason: str, code: str = "internal_error") -> None:
    with connect() as conn:
        queue.bury(conn, job.id, reason)
        if job.kind == "reconcile":
            conn.execute("UPDATE reconciliations SET status = 'failed', finished_at = now() WHERE id = %s", (job.payload["id"],))
            return
        doc = conn.execute("SELECT * FROM documents WHERE id = %s", (job.document_id,)).fetchone()
        if doc is None or doc["run"] != job.payload.get("run"):
            return
        store.event(conn, doc["id"], doc["run"], job.kind, "failed", reason[:500])
        if job.kind == "read" and job.lost and job.payload["first"] == job.payload["last"]:
            store.save_failed_page(conn, doc["id"], job.payload["first"], reason)
        else:
            store.set_status(
                conn, doc["id"], "failed", (code, reason[:500] if code != "internal_error" else "Processing failed after several attempts.")
            )
            return
    pipeline._extract_if_complete(doc)


def loop(stop) -> None:
    name = f"{socket.gethostname()}:{os.getpid()}"
    log.info("worker %s ready", name)
    while not stop.is_set():
        try:
            busy = work_once(name)
        except Exception:  # database away for a moment
            log.exception("worker loop error")
            busy = False
            stop.wait(3)
        if not busy:
            stop.wait(settings().worker_poll_seconds)


def _child(stop) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(processName)s %(levelname)s %(message)s")
    loop(stop)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--processes", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    n = ap.parse_args().processes
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(processName)s %(levelname)s %(message)s")
    migrate()

    ctx = mp.get_context("spawn")
    stop = ctx.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    procs = [ctx.Process(target=_child, args=(stop,), name=f"worker-{i + 1}") for i in range(n)]
    for p in procs:
        p.start()
    try:
        while not stop.is_set():
            time.sleep(1)
            for i, p in enumerate(procs):
                if not p.is_alive() and not stop.is_set():
                    log.error("%s died with exit code %s, starting another", p.name, p.exitcode)
                    procs[i] = ctx.Process(target=_child, args=(stop,), name=p.name)
                    procs[i].start()
    except KeyboardInterrupt:
        stop.set()
    for p in procs:
        p.join(timeout=30)


if __name__ == "__main__":
    main()
