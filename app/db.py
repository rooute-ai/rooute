"""SQLite access. Schema follows docs/database.md (the agreed design) table for table.

One database file lives in the Docker named volume. Images are files in the volume; rows
store only their path. Derived values (status, live groups, report counts) are computed by
queries, never stored. See repo.py.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
-- Application settings: admin password hash, signing secret, onboarding flag.
-- Not part of the agreed domain design; it holds configuration only.
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS citizens (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS departments (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    contact_email  TEXT,                      -- shared team inbox
    contact_phone  TEXT,                      -- shared team line
    description    TEXT NOT NULL DEFAULT ''   -- what it handles; used by AI routing
);

CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    department_id  TEXT NOT NULL REFERENCES departments(id),
    name           TEXT NOT NULL,
    email          TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS categories (
    id                INTEGER PRIMARY KEY,
    domain            TEXT NOT NULL,
    name              TEXT NOT NULL UNIQUE,
    description       TEXT,
    default_pain      INTEGER NOT NULL CHECK (default_pain BETWEEN 1 AND 10),
    default_effort    INTEGER NOT NULL CHECK (default_effort BETWEEN 1 AND 5),
    default_cost      INTEGER NOT NULL CHECK (default_cost BETWEEN 1 AND 5),
    group_radius_m    INTEGER NOT NULL,
    embedding         BLOB
);

CREATE TABLE IF NOT EXISTS problem_groups (
    id                      TEXT PRIMARY KEY,
    first_report_id         TEXT REFERENCES reports(id) DEFERRABLE INITIALLY DEFERRED,  -- location anchor
    category_id             INTEGER REFERENCES categories(id),
    title                   TEXT,
    summary                 TEXT,
    embedding               BLOB,
    embedding_model         TEXT,
    effort                  INTEGER CHECK (effort IS NULL OR effort BETWEEN 1 AND 5),
    cost                    INTEGER CHECK (cost IS NULL OR cost BETWEEN 1 AND 5),
    described_at            TEXT,
    status_description      TEXT,              -- staff: where it stands now
    plan                    TEXT,              -- staff: what will be done
    plan_due_at             TEXT,              -- staff: when we expect it fixed
    plan_updated_by         TEXT REFERENCES users(id),
    plan_updated_at         TEXT,
    merged_into_group_id    TEXT REFERENCES problem_groups(id) DEFERRABLE INITIALLY DEFERRED,
    merge_distance          REAL,
    merged_at               TEXT,
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS problem_groups_merged ON problem_groups(merged_into_group_id);

CREATE TABLE IF NOT EXISTS reports (
    id                  TEXT PRIMARY KEY,
    citizen_id          TEXT NOT NULL REFERENCES citizens(id),
    problem_group_id    TEXT NOT NULL REFERENCES problem_groups(id) DEFERRABLE INITIALLY DEFERRED,  -- fixed
    image_path          TEXT NOT NULL,
    lat                 REAL NOT NULL,
    lng                 REAL NOT NULL,
    accuracy_m          REAL,
    notes               TEXT,
    ai_summary          TEXT,
    embedding           BLOB,
    embedding_model     TEXT,
    category_id         INTEGER REFERENCES categories(id),   -- this report's triage
    category_distance   REAL,
    pain                INTEGER CHECK (pain IS NULL OR pain BETWEEN 1 AND 10),
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS reports_citizen ON reports(citizen_id);
CREATE INDEX IF NOT EXISTS reports_group ON reports(problem_group_id);

CREATE TABLE IF NOT EXISTS ai_jobs (
    id               TEXT PRIMARY KEY,
    report_id        TEXT REFERENCES reports(id),
    problem_group_id TEXT REFERENCES problem_groups(id),
    kind             TEXT NOT NULL CHECK (kind IN ('summarize', 'embed', 'triage', 'match', 'describe',
                                                   'route', 'map_suggestion', 'research')),
    status           TEXT NOT NULL DEFAULT 'queued',   -- mutable work state, owned by the AI worker
    model            TEXT,
    priority         INTEGER NOT NULL DEFAULT 0,
    attempts         INTEGER NOT NULL DEFAULT 0,
    run_after        TEXT,
    locked_until     TEXT,
    input            TEXT,
    output           TEXT,
    error            TEXT,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at      TEXT
);
CREATE INDEX IF NOT EXISTS ai_jobs_queue ON ai_jobs(status, priority, run_after);

-- Append-only ledger. The latest event (highest seq) is the current status.
CREATE TABLE IF NOT EXISTS problem_events (
    seq                  INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_group_id     TEXT NOT NULL REFERENCES problem_groups(id) DEFERRABLE INITIALLY DEFERRED,
    action               TEXT NOT NULL CHECK (action IN ('created', 'assigned', 'accepted', 'rejected',
                                                         'escalated', 'closed', 'reopened', 'merged')),
    resolution           TEXT CHECK (resolution IS NULL OR resolution IN ('fixed', 'wont_fix', 'not_municipal',
                                                                          'private_property', 'duplicate',
                                                                          'not_found')),
    image_path           TEXT,
    actor_type           TEXT NOT NULL CHECK (actor_type IN ('system', 'ai', 'user', 'citizen')),
    actor_user_id        TEXT REFERENCES users(id),
    job_id               TEXT REFERENCES ai_jobs(id),
    department_id        TEXT REFERENCES departments(id),
    suggested_next_text  TEXT,
    public_note          TEXT,                  -- why, in citizen words; closing note on closed
    internal_note        TEXT,
    created_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS problem_events_group ON problem_events(problem_group_id, seq);

-- Staff discussion. Citizens never write comments.
CREATE TABLE IF NOT EXISTS comments (
    id               TEXT PRIMARY KEY,
    problem_group_id TEXT NOT NULL REFERENCES problem_groups(id) DEFERRABLE INITIALLY DEFERRED,
    user_id          TEXT NOT NULL REFERENCES users(id),
    visibility       TEXT NOT NULL CHECK (visibility IN ('internal', 'public')),
    body             TEXT NOT NULL,
    image_path       TEXT,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS comments_group ON comments(problem_group_id, created_at);
"""

# Derived per docs/database.md ("Derived values"): one row per live problem group.
PROBLEM_QUEUE_VIEW = """
DROP VIEW IF EXISTS problem_queue;
CREATE VIEW problem_queue AS
WITH RECURSIVE roots(group_id, root_id) AS (
    SELECT id, id FROM problem_groups WHERE merged_into_group_id IS NULL
    UNION ALL
    SELECT g.id, r.root_id FROM problem_groups g JOIN roots r ON g.merged_into_group_id = r.group_id
),
latest AS (
    SELECT e.problem_group_id, e.action, e.department_id
    FROM problem_events e
    WHERE e.seq = (SELECT MAX(seq) FROM problem_events x
                   WHERE x.problem_group_id = e.problem_group_id AND x.action <> 'merged')
),
assigned AS (
    SELECT e.problem_group_id, e.department_id, e.created_at AS assigned_at
    FROM problem_events e
    WHERE e.action = 'assigned'
      AND e.seq = (SELECT MAX(x.seq) FROM problem_events x
                   WHERE x.problem_group_id = e.problem_group_id AND x.action = 'assigned')
),
rejects AS (
    SELECT problem_group_id, COUNT(*) AS n FROM problem_events WHERE action = 'rejected' GROUP BY problem_group_id
),
rep AS (
    SELECT r.problem_group_id AS group_id,
           root.root_id AS root_id,
           COUNT(*) AS reports,
           SUM(r.pain) AS pain_sum, AVG(r.pain) AS pain_avg, MAX(r.pain) AS pain_max,
           MIN(r.created_at) AS first_report_at, MAX(r.created_at) AS last_report_at
    FROM reports r JOIN roots root ON root.group_id = r.problem_group_id
    GROUP BY root.root_id
)
SELECT g.id AS problem_group_id,
       a.department_id AS department_id,
       CASE l.action
            WHEN 'accepted' THEN 'with_department'
            WHEN 'closed' THEN 'closed'
            ELSE 'looking_for_owner'
       END AS status,
       g.category_id,
       c.name AS category_name,
       rep.reports, rep.pain_sum, rep.pain_avg, rep.pain_max,
       g.effort, g.cost,
       rep.first_report_at, rep.last_report_at,
       a.assigned_at AS assigned_at,
       COALESCE(rj.n, 0) AS reject_count,
       fr.lat AS lat, fr.lng AS lng
FROM problem_groups g
JOIN latest l ON l.problem_group_id = g.id
JOIN rep ON rep.root_id = g.id
LEFT JOIN categories c ON c.id = g.category_id
LEFT JOIN reports fr ON fr.id = g.first_report_id
LEFT JOIN assigned a ON a.problem_group_id = g.id
LEFT JOIN rejects rj ON rj.problem_group_id = g.id
WHERE g.merged_into_group_id IS NULL
  AND l.action <> 'closed';
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Each request gets its own connection; FastAPI may run the dependency and the endpoint on different threads.
    conn = sqlite3.connect(db_path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


# Columns the AI worker added after the first schema. Additive and idempotent (checked against the live table).
ADDED_COLUMNS = {
    "categories": {
        "source": "TEXT",           # seed | llm (NULL = seed); llm rows are flagged 'AI-created' for staff review
        "embedding_model": "TEXT",  # model that produced categories.embedding (set for llm rows)
        "created_at": "TEXT",       # set for llm rows; drives the new-categories-per-hour cap
    },
    "reports": {
        "ai_vision": "TEXT",       # JSON: photo kind, real_problem, severity (describe stage)
        "image_sha256": "TEXT",    # duplicate-photo check (gate stage)
        "verdict": "TEXT",         # ok | suspect | spam (gate stage)
        "verdict_detail": "TEXT",  # JSON: reasons and scores
    },
    "departments": {
        "embedding": "BLOB",         # route stage, lazily: embedding of name + description
        "embedding_model": "TEXT",
        "embedding_sha256": "TEXT",  # hash of the embedded text; a changed description is re-embedded
    },
}


def ensure_columns(conn: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns.items():
            if name not in have:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                except sqlite3.OperationalError:  # the web app and the worker may start at the same moment
                    if name not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
                        raise


def _allow_merged_action(conn: sqlite3.Connection) -> None:
    """Databases created before 'merged' existed have the old CHECK; rebuild the ledger once."""
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'problem_events'").fetchone()["sql"]
    if "'merged'" in sql:
        return
    conn.execute("DROP VIEW IF EXISTS problem_queue")
    conn.execute("ALTER TABLE problem_events RENAME TO problem_events_old")
    conn.execute("DROP INDEX IF EXISTS problem_events_group")
    conn.executescript(SCHEMA)  # recreates problem_events with the new CHECK
    conn.execute("INSERT INTO problem_events SELECT * FROM problem_events_old")
    conn.execute("DROP TABLE problem_events_old")


def init_db(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        ensure_columns(conn)
        _allow_merged_action(conn)
        conn.executescript(PROBLEM_QUEUE_VIEW)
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
