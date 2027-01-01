from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).parent / "migrations"


@lru_cache
def pool() -> ConnectionPool:
    return ConnectionPool(
        settings().database_url, min_size=1, max_size=12, kwargs={"row_factory": dict_row}, open=True, timeout=10
    )


def connect():
    """A pooled connection as a context manager. Commits on success, rolls back on error."""
    return pool().connection()


def migrate() -> list[str]:
    """Apply numbered SQL files that have not run yet. Safe to call from several processes."""
    applied = []
    with psycopg.connect(settings().database_url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727201)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, at timestamptz DEFAULT now())")
        have = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name not in have:
                conn.execute(f.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
                applied.append(f.name)
    if applied:
        log.info("applied migrations: %s", ", ".join(applied))
    return applied


if __name__ == "__main__":
    print(migrate() or "nothing to do")
