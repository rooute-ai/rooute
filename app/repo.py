"""Domain logic on top of the agreed schema.

Rules from docs/database.md:
- Reports are written once; problem groups are overwritten as understanding grows; events are append-only.
- Status is derived from the latest event, never stored.
- A group merged into another is not live; a report belongs to the end of its merge chain.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import uuid
from dataclasses import dataclass, field

STATUS_LABELS = {
    "looking_for_owner": "Looking for an owner",
    "with_department": "With the responsible department",
    "closed": "Closed",
}

ASSIGNED_LABEL = "Assigned to a team"  # assigned, not yet accepted: the status key stays looking_for_owner

# Citizens never read the internal verdict word. Gate-closed reports are "low priority", with a way to appeal.
LOW_PRIORITY_NOTE = ("This report was triaged as a low priority issue. It is not being worked on right now. "
                     "If you think this is a mistake, you can appeal.")
LOW_PRIORITY_FINAL_NOTE = ("This report was triaged as a low priority issue after a person looked at your appeal. "
                           "It is not being worked on right now.")
APPEAL_NOTE = "Appeal received: a person will review this."
LOW_PRIORITY_LABEL = "Triaged as low priority"
APPEAL_LABEL = "Appeal under review"


def citizen_text(note: str) -> str:
    """Old rows carry the earlier public wording; the ledger is append-only, so map it when rendering."""
    return LOW_PRIORITY_NOTE if note.lower().startswith("closed as spam") else note


def _event_source(conn: sqlite3.Connection, group_id: str) -> tuple[str | None, str | None]:
    """(latest action, source in its internal note) for the group."""
    row = conn.execute(
        "SELECT action, internal_note FROM problem_events WHERE problem_group_id = ? AND action <> 'merged' "
        "ORDER BY seq DESC LIMIT 1", (group_id,)).fetchone()
    if row is None:
        return None, None
    try:
        data = json.loads(row["internal_note"]) if row["internal_note"] else None
    except ValueError:
        data = None
    return row["action"], (data.get("source") if isinstance(data, dict) else None)


def is_appealable(conn: sqlite3.Connection, group_id: str) -> bool:
    """True while the group sits closed by the gate and no appeal was made."""
    action, source = _event_source(conn, group_id)
    return action == "closed" and source == "gate"


def appeal(conn: sqlite3.Connection, report_id: str, reason: str) -> str | None:
    """Citizen appeal of a gate-closed report. Returns an error text, or None when recorded.

    Reopens the group (back in problem_queue), marks the report 'suspect' for human review, queues no AI job.
    """
    rep = conn.execute("SELECT id, problem_group_id FROM reports WHERE id = ?", (report_id,)).fetchone()
    if rep is None:
        return "not_found"
    gid = chain_end(conn, rep["problem_group_id"])
    if not is_appealable(conn, gid) or validate_event(conn, gid, "reopened", None, "", None):
        return "This report cannot be appealed."
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, actor_type, public_note, internal_note) "
        "VALUES (?, 'reopened', 'citizen', ?, ?)",
        (gid, APPEAL_NOTE, json.dumps({"source": "appeal", "reason": reason, "report_id": report_id},
                                      separators=(",", ":"))))
    if has_verdict(conn):
        conn.execute("UPDATE reports SET verdict = 'suspect' WHERE id = ?", (report_id,))
    return None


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
    """Create a report, the problem group it starts, a 'created' event and the first AI job (describe).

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
        "INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, input) VALUES (?, ?, ?, 'describe', ?)",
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
        "SELECT action FROM problem_events WHERE problem_group_id = ? AND action <> 'merged' "
        "ORDER BY seq DESC LIMIT 1", (group_id,)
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
    ai_read: dict | None = None
    pending: bool = False
    stage: str = "done"
    low_priority: bool = False
    appealable: bool = False


# ai_jobs.kind -> the stage word the citizen page shows.
JOB_STAGES = {"describe": "describing", "triage": "checking", "route": "routing",
              "summarize": "summarising", "embed": "embedding"}


def ai_progress(conn: sqlite3.Connection, report_id: str) -> tuple[bool, str]:
    """(pending, stage) from this report's unfinished jobs; the newest unfinished job is the current stage."""
    row = conn.execute(
        "SELECT kind FROM ai_jobs WHERE report_id = ? AND status IN ('queued', 'running') "
        "AND kind IN ('describe', 'triage', 'route', 'summarize', 'embed') "
        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (report_id,)
    ).fetchone()
    return (True, JOB_STAGES[row["kind"]]) if row else (False, "done")


def public_ai_read(raw: str | None) -> dict | None:
    """Only the four displayed summary fields, never anything else stored in ai_summary."""
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return {k: str(data.get(k) or "") for k in ("object", "problem", "severity", "setting")}


def tracker_json(view: "TrackerView") -> dict:
    """Exactly what the tracker page shows, as data, plus a hash so unchanged polls can return 304."""
    body = {
        "status": view.status,
        "status_label": view.status_label,
        "report_count": view.report_count,
        "status_description": view.status_description,
        "plan": view.plan,
        "plan_due_at": view.plan_due_at,
        "category": view.report["category_name"],
        "ai_read": view.ai_read,
        "pending": view.pending,
        "stage": view.stage,
        "low_priority": view.low_priority,
        "appealable": view.appealable,
        "journey": [{"at": i["at"], "kind": i["kind"], "text": i["text"]} for i in view.journey],
    }
    body["version"] = hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    return body


def tracker_view(conn: sqlite3.Connection, report_id: str) -> TrackerView | None:
    report = conn.execute(
        "SELECT r.*, c.name AS category_name FROM reports r LEFT JOIN categories c ON c.id = r.category_id "
        "WHERE r.id = ?", (report_id,)
    ).fetchone()
    if report is None:
        return None
    end = chain_end(conn, report["problem_group_id"])
    group = conn.execute("SELECT * FROM problem_groups WHERE id = ?", (end,)).fetchone()
    action, source = _event_source(conn, end)
    status = public_status(action)
    appealable = action == "closed" and source == "gate"
    appealed = action == "reopened" and source == "appeal"
    low_priority = appealable or (action == "closed" and source == "staff_review")
    label = (LOW_PRIORITY_LABEL if low_priority else APPEAL_LABEL if appealed
             else ASSIGNED_LABEL if action == "assigned" else STATUS_LABELS[status])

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
    journey = [{"at": e["created_at"], "kind": "event", "text": citizen_text(e["public_note"])} for e in events]
    journey += [{"at": c["created_at"], "kind": "comment", "text": c["body"]} for c in comments]
    journey.sort(key=lambda item: item["at"])

    pending, stage = ai_progress(conn, report_id)
    return TrackerView(
        pending=pending,
        stage=stage,
        ai_read=public_ai_read(report["ai_summary"]),
        report=report,
        status=status,
        status_label=label,
        low_priority=low_priority,
        appealable=appealable,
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
        " AND e.action <> 'merged' ORDER BY seq DESC LIMIT 1) AS latest_action "
        "FROM reports r ORDER BY r.created_at DESC LIMIT ?", (limit,)
    ).fetchall()


def citizen_reports(conn: sqlite3.Connection, citizen_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, created_at, notes, image_path FROM reports WHERE citizen_id = ? ORDER BY created_at DESC",
        (citizen_id,),
    ).fetchall()


# ---------- Dashboard (staff side) ----------
# Staff writes are events and plan fields only. Comments need a staff user row, and staff
# sign-in is not decided yet (docs/database.md, open questions), so comments wait.

# "merged" is written only by merge_groups, never by the event form.
EVENT_ACTIONS = ("assigned", "accepted", "rejected", "escalated", "closed", "reopened")
RESOLUTIONS = ("fixed", "wont_fix", "not_municipal", "private_property", "duplicate", "not_found")
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"


def current_assignment(conn: sqlite3.Connection, group_id: str) -> str | None:
    """Department of the latest 'assigned' event, or None if never assigned."""
    row = conn.execute(
        "SELECT department_id FROM problem_events WHERE problem_group_id = ? AND action = 'assigned' "
        "ORDER BY seq DESC LIMIT 1", (group_id,)
    ).fetchone()
    return row["department_id"] if row else None


def unassigned_reason(conn: sqlite3.Connection, group_id: str) -> str | None:
    """Why the router left the problem unassigned: the reason in the latest 'escalated' note (staff only)."""
    row = conn.execute("SELECT internal_note FROM problem_events WHERE problem_group_id = ? AND action = 'escalated' "
                       "ORDER BY seq DESC LIMIT 1", (group_id,)).fetchone()
    try:
        note = json.loads(row["internal_note"]) if row and row["internal_note"] else {}
    except ValueError:
        return None
    if not isinstance(note, dict):
        return None
    why = f"{note.get('source', '')}: {note.get('reason', '')}".strip(": ")
    return why[:160] or None


def queue_rows(conn: sqlite3.Connection, status: str | None = None, department_id: str | None = None,
               unsorted: bool = False) -> list[dict]:
    """Live problems for the dashboard, ranked by the placeholder score.

    Placeholder until Anna Marie owns the ranking: pain_sum / (effort + cost).
    Missing effort/cost fall back to the category defaults; missing pain falls back to
    default pain per report, because triage has not written pain yet.
    """
    rows = conn.execute(
        "SELECT q.*, d.name AS department_name, c.default_pain, c.default_effort, c.default_cost, "
        "g.effort AS g_effort, g.cost AS g_cost, g.status_description, g.plan_due_at "
        "FROM problem_queue q JOIN problem_groups g ON g.id = q.problem_group_id "
        "LEFT JOIN departments d ON d.id = q.department_id "
        "LEFT JOIN categories c ON c.id = q.category_id"
    ).fetchall()
    hidden = spam_group_ids(conn)
    suspect = suspect_group_ids(conn)
    items = []
    for r in rows:
        if r["problem_group_id"] in hidden:
            continue
        effort = r["g_effort"] or r["default_effort"] or 1
        cost = r["g_cost"] or r["default_cost"] or 1
        pain_sum = r["pain_sum"]
        if pain_sum is None:
            pain_sum = (r["default_pain"] or 1) * r["reports"]
        item = dict(r)
        item.update(needs_look=r["problem_group_id"] in suspect, effort=effort, cost=cost, pain_sum=pain_sum,
                    score=round(pain_sum / (effort + cost), 2),
                    unassigned_reason=unassigned_reason(conn, r["problem_group_id"]) if r["department_id"] is None else None)
        items.append(item)
    if status and status != "all":
        items = [i for i in items if i["status"] == status]
    if department_id:
        items = [i for i in items if i["department_id"] == department_id]
    if unsorted:
        items = [i for i in items if i["department_id"] is None]
    items.sort(key=lambda i: i["score"], reverse=True)
    return items


def queue_counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = queue_rows(conn)
    return {
        "all": len(rows),
        "looking_for_owner": sum(1 for r in rows if r["status"] == "looking_for_owner"),
        "with_department": sum(1 for r in rows if r["status"] == "with_department"),
        "unassigned": sum(1 for r in rows if r["department_id"] is None),
        "reports": sum(r["reports"] for r in rows),
    }


def ticket(conn: sqlite3.Connection, group_id: str) -> dict | None:
    group = conn.execute("SELECT * FROM problem_groups WHERE id = ?", (group_id,)).fetchone()
    if group is None:
        return None
    chain = [r["id"] for r in conn.execute(
        "WITH RECURSIVE down(id) AS (SELECT ? UNION ALL "
        "SELECT g.id FROM problem_groups g JOIN down d ON g.merged_into_group_id = d.id) SELECT id FROM down",
        (group_id,)).fetchall()]
    marks = ",".join("?" * len(chain))
    reports = conn.execute(
        f"SELECT r.*, c.name AS category_name FROM reports r LEFT JOIN categories c ON c.id = r.category_id "
        f"WHERE r.problem_group_id IN ({marks}) ORDER BY r.created_at", chain).fetchall()
    events = conn.execute(
        f"SELECT e.*, d.name AS department_name FROM problem_events e "
        f"LEFT JOIN departments d ON d.id = e.department_id "
        f"WHERE e.problem_group_id IN ({marks}) ORDER BY e.seq", chain).fetchall()
    category = None
    if group["category_id"]:
        category = conn.execute("SELECT * FROM categories WHERE id = ?", (group["category_id"],)).fetchone()
    latest = latest_action(conn, group_id)
    department = conn.execute("SELECT name FROM departments WHERE id = ?",
                              (current_assignment(conn, group_id),)).fetchone() if current_assignment(conn, group_id) else None
    return {
        "group": group,
        "reports": reports,
        "events": events,
        "category": category,
        "latest": latest,
        "status": public_status(latest),
        "live": group["merged_into_group_id"] is None and latest != "closed",
        "department_name": department["name"] if department else None,
        "department_id": current_assignment(conn, group_id),
    }


def validate_event(conn: sqlite3.Connection, group_id: str, action: str, department_id: str | None,
                   public_note: str, resolution: str | None) -> list[str]:
    errors: list[str] = []
    group = conn.execute("SELECT merged_into_group_id FROM problem_groups WHERE id = ?", (group_id,)).fetchone()
    if group is None:
        return ["That problem does not exist."]
    if group["merged_into_group_id"] is not None:
        return ["This report was merged into another problem. Act on the main problem instead."]
    if action not in EVENT_ACTIONS:
        return ["Unknown action."]
    latest = latest_action(conn, group_id)
    assigned = current_assignment(conn, group_id)
    if action == "assigned":
        exists = conn.execute("SELECT 1 FROM departments WHERE id = ?", (department_id or "",)).fetchone()
        if not exists:
            errors.append("Choose the department this problem goes to.")
        if latest == "closed":
            errors.append("Reopen the problem before assigning it.")
    elif action in ("accepted", "rejected"):
        if assigned is None:
            errors.append("Only an assigned problem can be accepted or rejected.")
        if latest == "closed":
            errors.append("Reopen the problem first.")
    elif action == "escalated":
        if latest == "closed":
            errors.append("Reopen the problem first.")
    elif action == "closed":
        if latest == "closed":
            errors.append("This problem is already closed.")
        if resolution not in RESOLUTIONS:
            errors.append("Choose how the problem was closed.")
        if not public_note:
            errors.append("Write a closing note that citizens will read.")
    elif action == "reopened":
        if latest != "closed":
            errors.append("Only a closed problem can be reopened.")
    return errors


def record_event(conn: sqlite3.Connection, group_id: str, action: str, *, department_id: str | None,
                 public_note: str, internal_note: str, resolution: str | None,
                 suggested_next_text: str) -> list[str]:
    errors = validate_event(conn, group_id, action, department_id, public_note, resolution)
    if errors:
        return errors
    if action in ("accepted", "rejected"):
        department_id = current_assignment(conn, group_id)  # the department that is answering
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, resolution, actor_type, department_id, "
        "suggested_next_text, public_note, internal_note) VALUES (?, ?, ?, 'user', ?, ?, ?, ?)",
        (group_id, action, resolution if action == "closed" else None, department_id,
         suggested_next_text or None, public_note or None, internal_note or None),
    )
    return []


def update_plan(conn: sqlite3.Connection, group_id: str, status_description: str, plan: str,
                plan_due_at: str) -> list[str]:
    import re
    group = conn.execute("SELECT merged_into_group_id FROM problem_groups WHERE id = ?", (group_id,)).fetchone()
    if group is None or group["merged_into_group_id"] is not None:
        return ["This problem cannot be edited."]
    if plan_due_at and not re.match(DATE_RE, plan_due_at):
        return ["The due date must look like 2026-12-31."]
    conn.execute(
        "UPDATE problem_groups SET status_description = ?, plan = ?, plan_due_at = ?, "
        "plan_updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
        (status_description or None, plan or None, plan_due_at or None, group_id),
    )
    return []


# ---------- Manual merge ("add to group") ----------

def _live(conn: sqlite3.Connection, group_id: str) -> bool:
    g = conn.execute("SELECT merged_into_group_id FROM problem_groups WHERE id = ?", (group_id,)).fetchone()
    return g is not None and g["merged_into_group_id"] is None and latest_action(conn, group_id) != "closed"


def merge_groups(conn: sqlite3.Connection, source: str, into: str, reason: str) -> tuple[dict, int]:
    """Manually add group `source` to group `into`. Returns (body, http status).

    merge_distance stays NULL: that marks the merge as manual. Runs in the caller's transaction.
    """
    if source == into:
        return {"error": "A problem cannot be added to itself."}, 400
    rows = {r["id"]: r for r in conn.execute(
        "SELECT id, category_id FROM problem_groups WHERE id IN (?, ?)", (source, into)).fetchall()}
    if source not in rows or into not in rows:
        return {"error": "That problem does not exist."}, 404
    if not _live(conn, source) or not _live(conn, into):
        return {"error": "Both problems must be open and not merged into another."}, 409
    if chain_end(conn, into) == source:  # defensive: never create a cycle
        return {"error": "That would create a cycle."}, 409
    cross = rows[source]["category_id"] != rows[into]["category_id"]
    conn.execute(
        "UPDATE problem_groups SET merged_into_group_id = ?, merged_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE id = ? AND merged_into_group_id IS NULL", (into, source))
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, actor_type, public_note, internal_note) "
        "VALUES (?, 'merged', 'user', ?, ?)",
        (into, "Another report of the same problem was added.",
         json.dumps({"source": "manual", "from_group": source, "reason": reason, "cross_category": cross},
                    separators=(",", ":"))))
    return {"ok": True, "into": into, "cross_category": cross}, 200


def _vec(blob: bytes | None) -> list[float] | None:
    if not blob or len(blob) % 4:
        return None
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _cosine(a: list[float] | None, b: list[float] | None) -> float | None:
    if not a or not b or len(a) != len(b):
        return None
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else None


def merge_candidates(conn: sqlite3.Connection, group_id: str, q: str = "", limit: int = 20) -> list[dict]:
    """Other live groups: most similar first (when embeddings exist), then oldest first."""
    me = conn.execute("SELECT embedding FROM problem_groups WHERE id = ?", (group_id,)).fetchone()
    mine = _vec(me["embedding"]) if me else None
    rows = conn.execute(
        "SELECT g.id, g.title, g.summary, g.embedding, g.created_at, g.category_id, c.name AS category_name, "
        "(SELECT image_path FROM reports r WHERE r.id = g.first_report_id) AS image_path "
        "FROM problem_groups g LEFT JOIN categories c ON c.id = g.category_id "
        "WHERE g.merged_into_group_id IS NULL AND g.id <> ?", (group_id,)).fetchall()
    needle = q.strip().lower()
    out = []
    for r in rows:
        if latest_action(conn, r["id"]) == "closed":
            continue
        text = " ".join(filter(None, (r["title"], r["summary"], r["category_name"], r["id"]))).lower()
        if needle and needle not in text:
            continue
        out.append({"id": r["id"], "title": r["title"] or r["category_name"] or "Being identified",
                    "category_name": r["category_name"], "image_path": r["image_path"],
                    "created_at": r["created_at"], "similarity": _cosine(mine, _vec(r["embedding"]))})
    out.sort(key=lambda c: c["created_at"])  # stable: oldest first among ties
    out.sort(key=lambda c: -(c["similarity"] if c["similarity"] is not None else -2))
    return out[:limit]


# ---------- Spam review (needs report.verdict, added by another PR) ----------

def has_verdict(conn: sqlite3.Connection) -> bool:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(reports)").fetchall()}
    return {"verdict", "verdict_detail"} <= cols


def spam_group_ids(conn: sqlite3.Connection) -> set[str]:
    """Groups closed by the gate as low priority: hidden from the main queue (suspect ones stay visible)."""
    if not has_verdict(conn):
        return set()
    return {r[0] for r in conn.execute("SELECT problem_group_id FROM reports WHERE verdict = 'spam'").fetchall()}


def suspect_group_ids(conn: sqlite3.Connection) -> set[str]:
    if not has_verdict(conn):
        return set()
    return {r[0] for r in conn.execute(
        "SELECT problem_group_id FROM reports WHERE verdict = 'suspect'").fetchall()}


def review_reports(conn: sqlite3.Connection) -> list[sqlite3.Row] | None:
    """Suspect and spam reports, or None when the verdict columns do not exist yet."""
    if not has_verdict(conn):
        return None
    rows = conn.execute(
        "SELECT id, created_at, image_path, notes, problem_group_id, verdict, verdict_detail FROM reports "
        "WHERE verdict IN ('suspect', 'spam') ORDER BY created_at DESC LIMIT 200").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        ev = conn.execute(
            "SELECT internal_note FROM problem_events WHERE problem_group_id = ? AND action = 'reopened' "
            "AND actor_type = 'citizen' AND internal_note LIKE ? ORDER BY seq DESC LIMIT 1",
            (r["problem_group_id"], '%"report_id":"' + r["id"] + '"%')).fetchone()
        d["appealed"] = ev is not None
        d["appeal_reason"] = (json.loads(ev["internal_note"]).get("reason") or "") if ev else ""
        out.append(d)
    return out


def release_report(conn: sqlite3.Connection, report_id: str) -> bool:
    """Mark a held report ok and queue the next pipeline step."""
    r = conn.execute("SELECT id, problem_group_id, image_path, notes FROM reports WHERE id = ? "
                     "AND verdict IN ('suspect', 'spam')", (report_id,)).fetchone()
    if r is None:
        return False
    conn.execute("UPDATE reports SET verdict = 'ok' WHERE id = ?", (report_id,))
    conn.execute(
        "INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, input) VALUES (?, ?, ?, 'summarize', ?)",
        (new_id(), r["id"], r["problem_group_id"], json.dumps({"image_path": r["image_path"], "notes": r["notes"]})))
    return True


def confirm_spam(conn: sqlite3.Connection, report_id: str) -> bool:
    """Keep it low priority. An appealed group is closed again, so it leaves the queue."""
    cur = conn.execute("UPDATE reports SET verdict = 'spam' WHERE id = ? AND verdict IN ('suspect', 'spam')",
                       (report_id,))
    if cur.rowcount != 1:
        return False
    gid = chain_end(conn, conn.execute("SELECT problem_group_id FROM reports WHERE id = ?",
                                       (report_id,)).fetchone()[0])
    if _event_source(conn, gid) == ("reopened", "appeal"):
        conn.execute(
            "INSERT INTO problem_events (problem_group_id, action, resolution, actor_type, public_note, "
            "internal_note) VALUES (?, 'closed', 'not_found', 'user', ?, ?)",
            (gid, LOW_PRIORITY_FINAL_NOTE, json.dumps({"source": "staff_review"}, separators=(",", ":"))))
    return True
