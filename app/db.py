"""SQLite access. One file in the data volume; schema is created idempotently on start."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    contact     TEXT,
    owner_type  TEXT NOT NULL DEFAULT 'municipal'
                CHECK (owner_type IN ('municipal', 'state', 'company', 'private')),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE
);

-- Which department owns which kind of problem (onboarding output, seed of the knowledge base).
CREATE TABLE IF NOT EXISTS department_categories (
    category_id   INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    department_id INTEGER NOT NULL REFERENCES departments(id) ON DELETE CASCADE,
    PRIMARY KEY (category_id, department_id)
);

-- Aggregated problems: one physical issue, possibly reported many times.
CREATE TABLE IF NOT EXISTS problems (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id    INTEGER REFERENCES categories(id),
    department_id  INTEGER REFERENCES departments(id),
    summary        TEXT,
    impact_score   REAL,
    priority       INTEGER,
    status         TEXT NOT NULL DEFAULT 'looking_for_owner'
                   CHECK (status IN ('looking_for_owner', 'with_department', 'solved')),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS reports (
    id            TEXT PRIMARY KEY,          -- public slug used in the tracker link
    citizen_id    TEXT NOT NULL,
    image_file    TEXT NOT NULL,
    lat           REAL NOT NULL,
    lng           REAL NOT NULL,
    accuracy_m    REAL,
    notes         TEXT,
    problem_id    INTEGER REFERENCES problems(id),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS reports_citizen ON reports(citizen_id);
CREATE INDEX IF NOT EXISTS reports_problem ON reports(problem_id);

-- Every routing step. Public_text is shown to citizens; internal notes never are.
CREATE TABLE IF NOT EXISTS routing_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id     INTEGER NOT NULL REFERENCES problems(id) ON DELETE CASCADE,
    department_id  INTEGER REFERENCES departments(id),
    actor          TEXT NOT NULL,            -- 'system', 'research-agent', or an admin label
    public_text    TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS comments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id   INTEGER NOT NULL REFERENCES problems(id) ON DELETE CASCADE,
    body         TEXT NOT NULL,
    is_public    INTEGER NOT NULL DEFAULT 0,
    author       TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Each request gets its own connection; FastAPI may run the dependency and the endpoint on different threads.
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def transaction(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
