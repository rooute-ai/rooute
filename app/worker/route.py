"""Stage route (ai_jobs.kind 'route'): pick the department with d1-3b, else escalate. Writes events only.

Criteria are built from the departments table (filled by onboarding): name and description per department,
plus an 'other' option. Rule (docs/decision-model.md): confident when p1 >= 0.85, p1 - p2 >= 0.30, the top
label is not 'other' and the problem is not on private property. Otherwise 'escalated' (human router queue).
There is no category -> department map in the schema, so when the phone is down on the last attempt we escalate.
"""

from __future__ import annotations

import json
import sqlite3

from .common import SUMMARY_FIELDS, Env, add_event, last_attempt
from .phone import PhoneError

MIN_P1, MIN_MARGIN, PRIVATE_AT = 0.85, 0.30, 0.5
OTHER = "None of the above, or unclear."
ESCALATE_NOTE = "We are working out which team should handle this."


def decide(probs: dict[str, float], private_p: float) -> tuple[str | None, str]:
    """Return (label or None, reason). Labels are the keys of probs ('other' is the escape hatch)."""
    ranked = sorted(probs.items(), key=lambda kv: -kv[1])
    (top, p1), p2 = ranked[0], (ranked[1][1] if len(ranked) > 1 else 0.0)
    if private_p >= PRIVATE_AT:
        return None, "private_property"
    if top == "other":
        return None, "other"
    if p1 < MIN_P1 or p1 - p2 < MIN_MARGIN:
        return None, "low_confidence"
    return top, "confident"


def department_options(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, str]]:
    """(criteria for the model, label -> department id). Labels are department names, made unique."""
    criteria, ids = {}, {}
    for d in conn.execute("SELECT id, name, description FROM departments ORDER BY name, id"):
        label, n = d["name"], 1
        while label in criteria or label == "other":
            n += 1
            label = f"{d['name']} ({n})"
        criteria[label] = f"{d['name']}: {d['description']}" if d["description"] else d["name"]
        ids[label] = d["id"]
    return criteria, ids


def _unit(x) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0.0 <= x <= 1.0:
        raise PhoneError(f"invalid probability: {x!r}")
    return float(x)


def ask(env: Env, state: str, criteria: dict[str, str]) -> tuple[dict[str, float], float]:
    answers = env.phone.systemone(state, {
        "dept": {"type": "choice", "instructions": "Which municipal department should handle this problem?",
                 "criteria": {**criteria, "other": OTHER}},
        "private_property": {"type": "noul", "instructions": "Is this on private property rather than public land?"}})
    try:
        probs = {k: round(_unit(v), 3) for k, v in answers["dept"]["probabilities"].items()}
        private_p = round(_unit(answers["private_property"]["noul"]), 3)
    except (KeyError, TypeError, AttributeError) as exc:
        raise PhoneError(f"bad routing answers: {type(exc).__name__}") from exc
    if not probs or not set(probs) <= {*criteria, "other"}:
        raise PhoneError("routing answer has unknown options")
    return probs, private_p


def escalate(conn: sqlite3.Connection, job: sqlite3.Row, note: dict) -> None:
    add_event(conn, job, "escalated", public_note=ESCALATE_NOTE, internal=note)


def stage_route(conn: sqlite3.Connection, job: sqlite3.Row, env: Env) -> None:
    gid = job["problem_group_id"]
    if conn.execute("SELECT 1 FROM problem_events WHERE problem_group_id = ? AND action != 'created'",
                    (gid,)).fetchone():
        return  # already routed or closed (retry, or the gate hid it)
    row = conn.execute(
        "SELECT r.ai_summary, r.notes, c.name AS category FROM reports r LEFT JOIN categories c ON c.id = r.category_id "
        "WHERE r.id = ?", (job["report_id"],)).fetchone()
    try:
        s = json.loads(row["ai_summary"] or "{}")
    except ValueError:
        s = {}
    parts = [f"{k}: {s[k]}" for k in SUMMARY_FIELDS if k in s] or [f"notes: {(row['notes'] or 'none')[:300]}"]
    if row["category"]:
        parts.append(f"category: {row['category']}")
    criteria, ids = department_options(conn)
    if not criteria:
        return escalate(conn, job, {"source": "none", "reason": "no_departments"})
    try:
        probs, private_p = ask(env, "; ".join(parts), criteria)
    except PhoneError as exc:
        if not last_attempt(env, job):
            raise  # retry the model first
        return escalate(conn, job, {"source": "fallback", "reason": "phone_unavailable", "error": str(exc)[:200]})
    label, reason = decide(probs, private_p)
    note = {"source": "d1-3b", "reason": reason, "dept": probs, "private_property": private_p}
    if label:
        name = conn.execute("SELECT name FROM departments WHERE id = ?", (ids[label],)).fetchone()[0]
        add_event(conn, job, "assigned", department_id=ids[label], public_note=f"Sent to the {name} department.",
                  internal=note)
    else:
        escalate(conn, job, note)
