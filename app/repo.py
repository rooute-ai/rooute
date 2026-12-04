"""Domain logic on top of the agreed schema.

Rules from docs/database.md:
- Reports are written once; problem groups are overwritten as understanding grows; events are append-only.
- Status is derived from the latest event, never stored.
- A group merged into another is not live; a report belongs to the end of its merge chain.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field

STATUS_LABELS = {
    "looking_for_owner": "Looking for an owner",
    "with_department": "With the responsible department",
    "closed": "Closed",
}

# Latest event action -> public status.
ACTION_STATUS = {
    "created": "looking_for_owner",
    "assigned": "looking_for_owner",
    "rejected": "looking_for_owner",
    "escalated": "looking_for_owner",
    "reopened": "looking_for_owner",
    "accepted": "with_department",
    "closed": "closed",
}


def new_id() -> str:
    return str(uuid.uuid4())


def ensure_citizen(conn: sqlite3.Connection, citizen_id: str | None) -> str:
    """Return an existing citizen id, or create a new citizen. Cookie values are uuids."""
    if citizen_id:
        row = conn.execute("SELECT id FROM citizens WHERE id = ?", (citizen_id,)).fetchone()
        if row:
            return row["id"]
    new = new_id()
    conn.execute("INSERT INTO citizens (id) VALUES (?)", (new,))
    return new


def create_report(conn: sqlite3.Connection, citizen_id: str, image_path: str, lat: float, lng: float,
                  accuracy_m: float | None, notes: str | None) -> str:
    """Create a report, the problem group it starts, a 'created' event and a summarize job.

    Runs in the caller's transaction. Both sides of the report/group link are checked at commit.
    """
    conn.execute("PRAGMA defer_foreign_keys = ON")
    report_id = new_id()
    group_id = new_id()
    conn.execute(
        "INSERT INTO problem_groups (id, first_report_id) VALUES (?, ?)", (group_id, report_id)
    )
    conn.execute(
        "INSERT INTO reports (id, citizen_id, problem_group_id, image_path, lat, lng, accuracy_m, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (report_id, citizen_id, group_id, image_path, lat, lng, accuracy_m, notes or None),
    )
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, actor_type) VALUES (?, 'created', 'citizen')",
        (group_id,),
    )
    conn.execute(
        "INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, input) VALUES (?, ?, ?, 'summarize', ?)",
        (new_id(), report_id, group_id, json.dumps({"image_path": image_path, "notes": notes})),
    )
    return report_id


def chain_end(conn: sqlite3.Connection, group_id: str) -> str:
    """Follow merged_into links to the live group at the end of the chain."""
    current = group_id
    seen: set[str] = set()
    while True:
        row = conn.execute(
            "SELECT merged_into_group_id FROM problem_groups WHERE id = ?", (current,)
        ).fetchone()
        if row is None or row["merged_into_group_id"] is None or current in seen:
            return current
        seen.add(current)
        current = row["merged_into_group_id"]


def latest_action(conn: sqlite3.Connection, group_id: str) -> str | None:
    row = conn.execute(
        "SELECT action FROM problem_events WHERE problem_group_id = ? ORDER BY seq DESC LIMIT 1", (group_id,)
    ).fetchone()
    return row["action"] if row else None


def public_status(action: str | None) -> str:
    return ACTION_STATUS.get(action or "created", "looking_for_owner")


@dataclass
class TrackerView:
    report: sqlite3.Row
    status: str
    status_label: str
    status_description: str | None
    plan: str | None
    plan_due_at: str | None
    report_count: int
    journey: list[dict] = field(default_factory=list)
    comments: list[sqlite3.Row] = field(default_factory=list)


def tracker_view(conn: sqlite3.Connection, report_id: str) -> TrackerView | None:
    report = conn.execute(
        "SELECT r.*, c.name AS category_name FROM reports r LEFT JOIN categories c ON c.id = r.category_id "
        "WHERE r.id = ?", (report_id,)
    ).fetchone()
    if report is None:
        return None
    end = chain_end(conn, report["problem_group_id"])
    group = conn.execute("SELECT * FROM problem_groups WHERE id = ?", (end,)).fetchone()
    status = public_status(latest_action(conn, end))

    # Every group that merged (directly or through others) into this one.
    chain_ids = [r["id"] for r in conn.execute(
        "WITH RECURSIVE down(id) AS (SELECT ? UNION ALL "
        "SELECT g.id FROM problem_groups g JOIN down d ON g.merged_into_group_id = d.id) SELECT id FROM down",
        (end,)
    ).fetchall()]
    placeholders = ",".join("?" * len(chain_ids))
    report_count = conn.execute(
        f"SELECT COUNT(*) FROM reports WHERE problem_group_id IN ({placeholders})", chain_ids
    ).fetchone()[0]

    # Citizen journey: public events and public comments, in time order, across the chain.
    events = conn.execute(
        f"SELECT created_at, action, public_note, department_id FROM problem_events "
        f"WHERE problem_group_id IN ({placeholders}) AND public_note IS NOT NULL ORDER BY created_at, seq",
        chain_ids,
    ).fetchall()
    comments = conn.execute(
        f"SELECT body, created_at FROM comments WHERE problem_group_id IN ({placeholders}) "
        f"AND visibility = 'public' ORDER BY created_at",
        chain_ids,
    ).fetchall()
    journey = [{"at": e["created_at"], "kind": "event", "text": e["public_note"]} for e in events]
    journey += [{"at": c["created_at"], "kind": "comment", "text": c["body"]} for c in comments]
    journey.sort(key=lambda item: item["at"])

    return TrackerView(
        report=report,
        status=status,
        status_label=STATUS_LABELS[status],
        status_description=group["status_description"],
        plan=group["plan"],
        plan_due_at=group["plan_due_at"],
        report_count=report_count,
        journey=journey,
    )


def admin_reports(conn: sqlite3.Connection, limit: int = 200) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT r.id, r.created_at, r.lat, r.lng, r.accuracy_m, r.notes, r.problem_group_id, "
        "(SELECT action FROM problem_events e WHERE e.problem_group_id = r.problem_group_id "
        " ORDER BY seq DESC LIMIT 1) AS latest_action "
        "FROM reports r ORDER BY r.created_at DESC LIMIT ?", (limit,)
    ).fetchall()


def citizen_reports(conn: sqlite3.Connection, citizen_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, created_at, notes, image_path FROM reports WHERE citizen_id = ? ORDER BY created_at DESC",
        (citizen_id,),
    ).fetchall()
