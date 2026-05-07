"""A8 input validation: empty topic, future date, duplicate ID.

Empty-topic and unique-source_file are enforced at the SQL layer.
Future-date is enforced at the API layer (Pydantic) — modern SQLite
forbids non-deterministic date('now') inside CHECK constraints.
"""
import os
import sqlite3
from datetime import date, timedelta

import pytest
from pydantic import ValidationError


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def conn(db_path):
    os.environ["DB_PATH"] = str(db_path)
    import importlib
    import app.config as config
    importlib.reload(config)
    import app.db as db
    importlib.reload(db)
    db.bootstrap()
    c = db.connect()
    yield c
    c.close()


def test_rejects_empty_topic(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO debates (topic, transcript) VALUES (?, ?)", ("", "some content"),
        )


def test_pydantic_rejects_future_date():
    from app.models import DebateCreate

    future = date.today() + timedelta(days=1)
    with pytest.raises(ValidationError) as ei:
        DebateCreate(topic="topic", transcript="content", date=future)
    assert "future" in str(ei.value).lower()


def test_pydantic_accepts_today_and_past():
    from app.models import DebateCreate

    DebateCreate(topic="t", transcript="x", date=date.today())
    DebateCreate(topic="t", transcript="x", date=date.today() - timedelta(days=365))


def test_unique_source_file(conn):
    conn.execute(
        "INSERT INTO debates (topic, transcript, source_file) VALUES (?, ?, ?)",
        ("t1", "x", "same.docx"),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO debates (topic, transcript, source_file) VALUES (?, ?, ?)",
            ("t2", "y", "same.docx"),
        )
