"""Stage embed (ai_jobs.kind 'embed'): embed the summary, triage the category by nearest embedding, set pain."""

from __future__ import annotations

import json
import math
import sqlite3

from .common import SUMMARY_FIELDS, Env, enqueue, now
from .phone import from_blob, to_blob


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def embed_categories(conn: sqlite3.Connection, env: Env) -> None:
    """Fill categories.embedding where missing (once per category, in chunks)."""
    rows = conn.execute("SELECT id, domain, name FROM categories WHERE embedding IS NULL").fetchall()
    for i in range(0, len(rows), 25):
        chunk = rows[i:i + 25]
        for r, v in zip(chunk, env.phone.embed([f"{r['domain']}: {r['name']}" for r in chunk])):
            conn.execute("UPDATE categories SET embedding = ? WHERE id = ?", (to_blob(v), r["id"]))
    conn.commit()


def summary_text(summary: dict) -> str:
    return "; ".join(summary[k] for k in SUMMARY_FIELDS)


def stage_embed(conn: sqlite3.Connection, job: sqlite3.Row, env: Env) -> None:
    rep = conn.execute("SELECT id, notes, ai_summary, problem_group_id FROM reports WHERE id = ?",
                       (job["report_id"],)).fetchone()
    summary = json.loads(rep["ai_summary"]) if rep["ai_summary"] else None
    text = summary_text(summary) if summary else rep["notes"]
    embed_categories(conn, env)
    vec = env.phone.embed([text])[0]
    cats = conn.execute("SELECT id, default_pain, embedding FROM categories WHERE embedding IS NOT NULL").fetchall()
    if cats:
        best, sim = max(((c, cosine(vec, from_blob(c["embedding"]))) for c in cats), key=lambda x: x[1])
        category_id, distance, pain = best["id"], 1 - sim, best["default_pain"]
    else:
        category_id = distance = pain = None
    model = env.phone.embed_model
    conn.execute("UPDATE reports SET embedding = ?, embedding_model = ?, category_id = ?, category_distance = ?, "
                 "pain = ? WHERE id = ?", (to_blob(vec), model, category_id, distance, pain, rep["id"]))
    conn.execute("UPDATE problem_groups SET category_id = ?, title = COALESCE(title, ?), summary = ?, embedding = ?, "
                 "embedding_model = ?, described_at = ? WHERE id = ?",
                 (category_id, f"{summary['object']}: {summary['problem']}" if summary else None, text, to_blob(vec),
                  model, now(), rep["problem_group_id"]))
    enqueue(conn, job, "route")
