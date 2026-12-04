import csv
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, g, jsonify, render_template, request, send_from_directory

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
IMAGE_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "rouute.db"
SEED_CSV = Path(__file__).parent / "seed" / "categories.csv"
MAX_ACCURACY_M = 200
MAX_IMAGE_BYTES = 10 * 1024 * 1024
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES + 1024 * 1024


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def init_db():
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript((Path(__file__).parent / "schema.sql").read_text())
    if conn.execute("SELECT COUNT(*) FROM category").fetchone()[0] == 0 and SEED_CSV.exists():
        with SEED_CSV.open(newline="") as f:
            for r in csv.DictReader(f):
                conn.execute(
                    "INSERT INTO category (id, domain, name, default_pain, default_effort, default_cost, group_radius_m)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (r["id"], r["domain"], r["name"], r["default_pain"], r["default_effort"],
                     r["default_cost"], r["group_radius_m"]),
                )
    conn.commit()
    conn.close()


init_db()


app.jinja_env.filters["fromjson"] = json.loads


@app.get("/")
def form():
    return render_template("form.html", max_accuracy=MAX_ACCURACY_M)


@app.post("/api/reports")
def create_report():
    if request.form.get("website"):  # honeypot
        return jsonify(error="rejected"), 400
    citizen_id = request.form.get("citizen_id", "")
    if not UUID_RE.match(citizen_id):
        return jsonify(error="Missing citizen id"), 400
    image = request.files.get("image")
    if not image or not image.mimetype.startswith("image/"):
        return jsonify(error="A photo is required"), 400
    try:
        lat = float(request.form["lat"])
        lng = float(request.form["lng"])
        accuracy = float(request.form.get("accuracy") or "nan")
    except (KeyError, ValueError):
        return jsonify(error="A location is required"), 400
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return jsonify(error="Location out of range"), 400
    if accuracy != accuracy or accuracy > MAX_ACCURACY_M:
        return jsonify(error=f"Location is not accurate enough (needs better than {MAX_ACCURACY_M} m)"), 400
    notes = (request.form.get("notes") or "").strip()[:2000] or None

    data = image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        return jsonify(error="Photo is too large"), 400
    report_id, group_id, ts = str(uuid.uuid4()), str(uuid.uuid4()), now()
    rel_path = f"{report_id}.jpg"
    (IMAGE_DIR / rel_path).write_bytes(data)

    conn = db()
    with conn:
        conn.execute("INSERT OR IGNORE INTO citizen (id, created_at) VALUES (?,?)", (citizen_id, ts))
        conn.execute("INSERT INTO problem_group (id, first_report_id, created_at) VALUES (?,?,?)",
                     (group_id, report_id, ts))
        conn.execute(
            "INSERT INTO report (id, citizen_id, problem_group_id, image_path, lat, lng, accuracy_m, notes,"
            " intake, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (report_id, citizen_id, group_id, rel_path, lat, lng, accuracy, notes, "new_group", ts),
        )
        conn.execute(
            "INSERT INTO problem_event (problem_group_id, action, actor_type, public_note, created_at)"
            " VALUES (?,?,?,?,?)",
            (group_id, "created", "citizen", "Report received.", ts),
        )
        conn.execute("INSERT INTO ai_job (id, report_id, problem_group_id, kind, status, created_at) VALUES (?,?,?,?,?,?)",
                     (str(uuid.uuid4()), report_id, group_id, "summarize", "queued", ts))
    return jsonify(id=report_id, url=f"/r/{report_id}")


@app.get("/r/<report_id>")
def report_page(report_id):
    if not UUID_RE.match(report_id):
        abort(404)
    row = db().execute("SELECT * FROM report WHERE id = ?", (report_id,)).fetchone()
    if not row:
        abort(404)
    # Follow merged_into_group_id to the surviving group.
    gid = row["problem_group_id"]
    while True:
        nxt = db().execute("SELECT merged_into_group_id FROM problem_group WHERE id = ?", (gid,)).fetchone()[0]
        if not nxt:
            break
        gid = nxt
    events = db().execute(
        "SELECT action, public_note, created_at FROM problem_event WHERE problem_group_id = ? ORDER BY seq",
        (gid,),
    ).fetchall()
    count = db().execute(
        "SELECT COUNT(*) FROM report WHERE problem_group_id = ?", (gid,)
    ).fetchone()[0]
    last = events[-1]["action"] if events else "created"
    status = "With the responsible department" if last == "accepted" else (
        "Closed" if last == "closed" else "Looking for an owner")
    cat = db().execute("SELECT name, domain FROM category WHERE id = ?", (row["category_id"],)).fetchone()
    job = db().execute("SELECT status FROM ai_job WHERE report_id = ?", (report_id,)).fetchone()
    pending = bool(job) and job["status"] in ("queued", "running")
    return render_template("report.html", r=row, events=events, status=status, count=count, cat=cat, pending=pending)


@app.get("/images/<report_id>")
def image(report_id):
    if not UUID_RE.match(report_id):
        abort(404)
    return send_from_directory(IMAGE_DIR, f"{report_id}.jpg", mimetype="image/jpeg")


@app.get("/healthz")
def healthz():
    return "ok"
