"""Shared bits of the worker stages: context, timestamps, queueing, events."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .phone import Phone

# Stage -> ai_jobs.kind (the table's CHECK list is fixed by docs/database.md):
# photo analysis = describe, spam gate = triage, department routing = route, summary = summarize, embed = embed.
GATE_KIND = "triage"
SUMMARY_FIELDS = ["object", "problem", "severity", "setting"]


@dataclass
class Env:
    phone: Phone
    images_dir: Path
    max_attempts: int = 5
    spam_gate: bool = True  # SPAM_GATE=off stubs the gate: every report is ok


def now(delta_s: float = 0) -> str:
    t = datetime.now(timezone.utc) + timedelta(seconds=delta_s)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"  # same format as the schema default


def last_attempt(env: Env, job: sqlite3.Row) -> bool:
    return job["attempts"] >= env.max_attempts  # attempts is incremented when the job is claimed


def enqueue(conn: sqlite3.Connection, job: sqlite3.Row, kind: str) -> None:
    conn.execute(
        "INSERT INTO ai_jobs (id, report_id, problem_group_id, kind) VALUES (?, ?, ?, ?)",
        (str(uuid.uuid4()), job["report_id"], job["problem_group_id"], kind),
    )


def add_event(conn: sqlite3.Connection, job: sqlite3.Row, action: str, *, department_id: str | None = None,
              resolution: str | None = None, public_note: str | None = None, internal: dict | None = None) -> None:
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, resolution, actor_type, job_id, department_id, "
        "public_note, internal_note) VALUES (?, ?, ?, 'ai', ?, ?, ?, ?)",
        (job["problem_group_id"], action, resolution, job["id"], department_id, public_note,
         json.dumps(internal, separators=(",", ":")) if internal is not None else None),
    )
