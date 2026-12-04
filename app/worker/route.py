"""Stage route (ai_jobs.kind 'route'): pick the department, tiered. Writes events only.

Tier 1, d1-3b (docs/decision-model.md): one choice question over the departments (name + short description, plus
'other'). Confident when p1 >= 0.85, p1 - p2 >= 0.30, the top label is not 'other' and the problem is not on private
property -> 'assigned' (internal source d1).
Tier 2 (route_llm.py): when d1 is unsure, or cannot answer on the last attempt (400/context error included), the chat
LLM picks from two shortlists (decision-based and embedding-based) with a validated json_schema reply. Accepted only
when matches_a_department, confidence >= 0.7 and the id is in the union -> 'assigned' (internal source llm).
Tier 3: still nothing -> 'escalated' with no department. The dashboard shows those as the Unassigned queue
(problem_queue rows without a department); staff assign them with the normal assign action.
"""

from __future__ import annotations

import json
import sqlite3

from .common import SUMMARY_FIELDS, Env, add_event, last_attempt
from .phone import PhoneError
from .route_llm import accepted, ask_llm, build_candidates, decision_ids, embedding_ids, short_description

MIN_P1, MIN_MARGIN, PRIVATE_AT = 0.85, 0.30, 0.5
D1_TOKEN_BUDGET = 3000  # phone ctx is 4096; leave room for the state text and the d1 wrapper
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


def est_tokens(text: str) -> int:
    return len(text) // 3 + 1  # pessimistic chars-per-token for English/Czech; no tokenizer on the server


def department_options(conn: sqlite3.Connection, budget: int = D1_TOKEN_BUDGET) -> tuple[dict[str, str], dict[str, str]]:
    """(criteria for the model, label -> department id). Labels are department names, made unique.
    Descriptions shrink in steps until the criteria fit D1_TOKEN_BUDGET (50 departments must not 400)."""
    depts = conn.execute("SELECT id, name, description FROM departments ORDER BY name, id").fetchall()
    for level in (0, 1, 2):
        criteria, ids = {}, {}
        for d in depts:
            label, n = d["name"], 1
            while label in criteria or label == "other":
                n += 1
                label = f"{d['name']} ({n})"
            short = short_description(d["description"] or "", level)
            criteria[label] = f"{d['name']}: {short}" if short else d["name"]
            ids[label] = d["id"]
        if est_tokens(json.dumps(criteria)) <= budget:
            break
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


def assign(conn: sqlite3.Connection, job: sqlite3.Row, dept_id: str, note: dict) -> None:
    name = conn.execute("SELECT name FROM departments WHERE id = ?", (dept_id,)).fetchone()[0]
    add_event(conn, job, "assigned", department_id=dept_id, public_note=f"Sent to the {name} department.",
              internal=note)


def report_text(row: sqlite3.Row) -> tuple[str, str]:
    """(state for d1, richer text for the LLM: summary + notes + vision fields)."""
    try:
        s = json.loads(row["ai_summary"] or "{}")
    except ValueError:
        s = {}
    parts = [f"{k}: {s[k]}" for k in SUMMARY_FIELDS if k in s] or [f"notes: {(row['notes'] or 'none')[:300]}"]
    if row["category"]:
        parts.append(f"category: {row['category']}")
    state = "; ".join(parts)
    rich = state
    if row["notes"] and "notes:" not in state:
        rich += f"; notes: {row['notes'][:300]}"
    try:
        v = json.loads(row["ai_vision"]) if row["ai_vision"] else None
    except ValueError:
        v = None
    if isinstance(v, dict) and {"kind", "severity"} <= set(v):
        rich += f"; photo shows {v['kind']}, severity {v['severity']}"
    return state, rich


def stage_route(conn: sqlite3.Connection, job: sqlite3.Row, env: Env) -> None:
    gid = job["problem_group_id"]
    if conn.execute("SELECT 1 FROM problem_events WHERE problem_group_id = ? AND action != 'created'",
                    (gid,)).fetchone():
        return  # already routed or closed (retry, or the gate hid it)
    row = conn.execute(
        "SELECT r.ai_summary, r.notes, r.ai_vision, c.name AS category FROM reports r "
        "LEFT JOIN categories c ON c.id = r.category_id WHERE r.id = ?", (job["report_id"],)).fetchone()
    state, rich = report_text(row)
    criteria, ids = department_options(conn, D1_TOKEN_BUDGET if getattr(env.phone, "small_context", True) else 10**9)
    if not criteria:
        return escalate(conn, job, {"source": "none", "reason": "no_departments"})
    probs, note = None, {}
    try:
        probs, private_p = ask(env, state, criteria)
    except PhoneError as exc:
        if not last_attempt(env, job):
            raise  # retry d1 first; a 400 or context error falls through to the LLM on the last attempt
        note = {"d1": "failed", "d1_error": str(exc)[:200]}
    if probs is not None:
        label, reason = decide(probs, private_p)
        note = {"source": "d1", "reason": reason, "dept": probs, "private_property": private_p}
        if label:
            return assign(conn, job, ids[label], note)
        if reason == "private_property":
            return escalate(conn, job, note)
    a_ids = decision_ids(probs, ids)
    try:
        b_ids = embedding_ids(conn, job, env, rich)
        cands = build_candidates(conn, a_ids, b_ids)
        pick = ask_llm(env, rich, cands) if cands else None
    except PhoneError as exc:
        if not last_attempt(env, job):
            raise
        return escalate(conn, job, {**note, "source": "fallback", "reason": "phone_unavailable",
                                    "error": str(exc)[:200]})
    if pick is None:
        return escalate(conn, job, {**note, "source": "llm", "reason": "invalid_output"})
    note = {**note, "source": "llm", "reason": pick["reason"], "confidence": pick["confidence"],
            "department_id": pick["department_id"], "list_a": a_ids, "list_b": b_ids}
    if accepted(pick):
        return assign(conn, job, pick["department_id"], note)
    escalate(conn, job, {**note, "outcome": "low_confidence" if pick["matches_a_department"] else "no_match"})
