"""Route stage: pick the department with d1-3b (one typed call), else the category->department prior. Events only."""
import csv, json, os
from datetime import datetime, timezone
from pathlib import Path

SEED = next(p for p in (Path(__file__).parent / "seed", Path(__file__).parent.parent / "seed") if p.exists())  # docker / repo
VISION_MODEL = os.environ.get("VISION_MODEL", "d1-3b")
MIN_P1, MIN_MARGIN, PRIVATE_AT, MAX_ATTEMPTS = 0.85, 0.30, 0.5, 5
SUMMARY_FIELDS = ["object", "problem", "severity", "setting"]
OTHER = "None of the above, or unclear."
ESCALATE_NOTE = "We are working out which team should handle this."


def post(url, body, headers=None, timeout=120):
    import worker  # lazy: worker imports this module
    return worker.post(url, body, headers, timeout)


def load_seed(db):
    """Idempotent: fill DEPARTMENT and the category->department map (table created here)."""
    db.execute("CREATE TABLE IF NOT EXISTS category_department (category_id INTEGER PRIMARY KEY REFERENCES category(id),"
               " department_id TEXT NOT NULL REFERENCES department(id))")
    for r in csv.DictReader(open(SEED / "departments.csv", encoding="utf-8")):
        db.execute("INSERT OR IGNORE INTO department (id, name, contact_email, contact_phone, description) VALUES (?,?,?,?,?)",
                   (r["id"], r["name"], r["contact_email"], r["contact_phone"], r["description"]))
    for r in csv.DictReader(open(SEED / "category_department.csv", encoding="utf-8")):
        db.execute("INSERT OR IGNORE INTO category_department VALUES (?,?)", (int(r["category_id"]), r["department_id"]))
    db.commit()


def decide(probs, private_p):
    """Return (department_id or None, reason). Rule from docs/decision-model.md."""
    ranked = sorted(probs.items(), key=lambda kv: -kv[1])
    (top, p1), p2 = ranked[0], (ranked[1][1] if len(ranked) > 1 else 0.0)
    if private_p >= PRIVATE_AT:
        return None, "private_property"
    if top == "other":
        return None, "other"
    if p1 < MIN_P1 or p1 - p2 < MIN_MARGIN:
        return None, "low_confidence"
    return top, "confident"


def ask(db, state):
    import worker
    depts = db.execute("SELECT id, name, description FROM department ORDER BY id").fetchall()
    criteria = {d["id"]: f"{d['name']}: {d['description']}" for d in depts}
    criteria["other"] = OTHER
    r = post(f"{worker.PROXY}/systemone", {"model": VISION_MODEL, "state": state, "questions": {
        "dept": {"type": "choice", "instructions": "Which municipal department should handle this problem?", "criteria": criteria},
        "private_property": {"type": "noul", "instructions": "Is this on private property rather than public land?"}}},
        {"Authorization": f"Bearer {worker.KEY}"}, timeout=180)["answers"]
    return {k: round(v, 3) for k, v in r["dept"]["probabilities"].items()}, round(r["private_property"]["noul"], 3)


def event(db, job, action, dept=None, public_note=None, internal=None):
    db.execute("INSERT INTO problem_event (problem_group_id, action, actor_type, job_id, department_id, public_note, internal_note,"
               " created_at) VALUES (?,?,?,?,?,?,?,?)", (job["problem_group_id"], action, "ai", job["id"], dept, public_note,
               json.dumps(internal, separators=(",", ":")), datetime.now(timezone.utc).isoformat(timespec="seconds")))


def assigned(db, job, dept, internal):
    name = db.execute("SELECT name FROM department WHERE id = ?", (dept,)).fetchone()[0]
    event(db, job, "assigned", dept, f"Sent to the {name} department.", internal)


def stage_route(db, job):
    gid = job["problem_group_id"]
    if db.execute("SELECT 1 FROM problem_event WHERE problem_group_id = ? AND action != 'created'", (gid,)).fetchone():
        return  # already routed (retry or merged re-run)
    g = db.execute("SELECT g.summary, c.id AS cat_id, c.name AS cat FROM problem_group g LEFT JOIN category c ON c.id = g.category_id"
                   " WHERE g.id = ?", (gid,)).fetchone()
    try:
        s = json.loads(g["summary"] or "{}")
    except ValueError:
        s = {}
    state = "; ".join([f"{k}: {s[k]}" for k in SUMMARY_FIELDS if k in s] + [f"category: {g['cat']}"])
    try:
        probs, private_p = ask(db, state)
    except Exception as e:
        if job["attempts"] + 1 < MAX_ATTEMPTS:
            raise  # retry the model first
        row = db.execute("SELECT department_id FROM category_department WHERE category_id = ?", (g["cat_id"],)).fetchone()
        note = {"source": "category_map", "error": str(e)[:200]}
        if row:
            assigned(db, job, row[0], note)
        else:
            event(db, job, "escalated", None, ESCALATE_NOTE, note)
        return
    dept, reason = decide(probs, private_p)
    note = {"source": "d1-3b", "reason": reason, "dept": probs, "private_property": private_p}
    if dept:
        assigned(db, job, dept, note)
    else:
        event(db, job, "escalated", None, ESCALATE_NOTE, note)
