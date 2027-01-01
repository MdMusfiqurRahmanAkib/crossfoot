"""Tests run against a real Postgres. Set XF_TEST_DATABASE_URL to a server where a database may be
created, for example postgresql://crossfoot:crossfoot@localhost:5432/postgres. The suite makes its
own database and drops it again."""

from __future__ import annotations

import os
import random
import uuid

import psycopg
import pytest

ADMIN = os.environ.get("XF_TEST_DATABASE_URL", "postgresql://crossfoot:crossfoot@localhost:5432/postgres")
NAME = f"crossfoot_test_{uuid.uuid4().hex[:8]}"
os.environ["XF_DATABASE_URL"] = ADMIN.rsplit("/", 1)[0] + "/" + NAME
os.environ["XF_LLM_MODE"] = "off"
os.environ.pop("XF_API_KEY", None)

from crossfoot import worker  # noqa: E402
from crossfoot.config import settings  # noqa: E402
from crossfoot.db import connect, migrate, pool  # noqa: E402
from evaluation import synth  # noqa: E402


@pytest.fixture(scope="session")
def database():
    try:
        with psycopg.connect(ADMIN, autocommit=True, connect_timeout=3) as c:
            c.execute(f'CREATE DATABASE "{NAME}"')
    except psycopg.OperationalError as e:
        pytest.skip(f"no Postgres for the database tests: {e}")
    migrate()
    yield
    pool().close()
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'DROP DATABASE "{NAME}" WITH (FORCE)')


@pytest.fixture
def db(database, tmp_path, monkeypatch):
    monkeypatch.setattr(settings(), "storage_dir", tmp_path)
    with connect() as c:
        c.execute("TRUNCATE documents, jobs, reconciliations CASCADE")
    return connect


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from crossfoot.api.app import api, app, require_key  # noqa: F401

    return TestClient(app)


@pytest.fixture
def drain():
    """Do all waiting work in this process, skipping the back-off between attempts."""

    def run(limit=500):
        for _ in range(limit):
            if not worker.work_once("test"):
                with connect() as c:
                    waiting = c.execute("UPDATE jobs SET run_after = now() WHERE status = 'queued' RETURNING id").fetchall()
                if not waiting:
                    return
        raise AssertionError("the queue never emptied")

    return run


@pytest.fixture
def invoice():
    """Build one generated invoice: invoice('plain', fault=None, lines=3) -> (Invoice, pdf bytes)."""
    templates = {t.name: t for t in synth.TRAIN + synth.HELD_OUT}

    def build(template="plain", fault=None, lines=3, seed=1, currency=True):
        rng = random.Random(seed)
        while True:
            inv = synth.make(rng, templates[template], fault, lines)
            # dollars are left out: they make 03/04 ambiguous, which has tests of its own
            if (inv.currency is not None) == currency and inv.currency != "USD" and not inv.shown["discount"] and not inv.shown["shipping"]:
                return inv, synth.draw(inv, templates[template], rng)

    return build


@pytest.fixture
def send(client):
    def upload(*files):
        r = client.post("/api/documents", files=[("files", f) for f in files])
        assert r.status_code == 202, r.text
        return r.json()["files"]

    return upload
