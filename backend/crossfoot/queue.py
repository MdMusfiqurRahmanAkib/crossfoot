"""A job queue in the same Postgres database as everything else.

The usual choice here is Redis with BullMQ or Celery. Keeping jobs beside the data means a
document row and its first job are committed together or not at all, so an upload cannot be
accepted and then forgotten. SKIP LOCKED lets workers claim without blocking each other, and the
volume (thousands of documents a day) is far below where that stops being comfortable.
"""

from __future__ import annotations

from dataclasses import dataclass

from psycopg.types.json import Jsonb

from .config import settings


@dataclass
class Job:
    id: int
    kind: str
    document_id: str | None
    payload: dict
    attempts: int
    lost: bool  # the previous worker vanished while holding it


def enqueue(conn, kind: str, document_id=None, payload: dict | None = None, priority: int = 0) -> None:
    conn.execute(
        "INSERT INTO jobs (kind, document_id, payload, priority) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (kind, document_id, Jsonb(payload or {}), priority),
    )


def claim(conn, worker: str) -> Job | None:
    row = conn.execute(
        """
        WITH next AS (
            SELECT id, status = 'running' AS lost FROM jobs
            WHERE (status = 'queued' AND run_after <= now())
               OR (status = 'running' AND leased_until < now())
            ORDER BY priority, id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE jobs j
           SET status = 'running', worker = %s, attempts = attempts + 1,
               leased_until = now() + make_interval(secs => %s)
          FROM next WHERE j.id = next.id
        RETURNING j.id, j.kind, j.document_id, j.payload, j.attempts, next.lost
        """,
        (worker, settings().job_lease_seconds),
    ).fetchone()
    return Job(**row) if row else None


def renew(conn, job_id: int, worker: str) -> bool:
    cur = conn.execute(
        "UPDATE jobs SET leased_until = now() + make_interval(secs => %s) WHERE id = %s AND worker = %s AND status = 'running'",
        (settings().job_lease_seconds, job_id, worker),
    )
    return cur.rowcount == 1


def finish(conn, job_id: int) -> None:
    conn.execute("UPDATE jobs SET status = 'done', finished_at = now(), leased_until = NULL WHERE id = %s", (job_id,))


def retry_later(conn, job_id: int, error: str, seconds: float) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'queued', leased_until = NULL, last_error = %s, run_after = now() + make_interval(secs => %s) WHERE id = %s",
        (error[:2000], seconds, job_id),
    )


def bury(conn, job_id: int, error: str) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'dead', finished_at = now(), leased_until = NULL, last_error = %s WHERE id = %s",
        (error[:2000], job_id),
    )
