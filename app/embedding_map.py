"""Public live embedding map: GET /map (page) and GET /api/embedding-map (JSON).

PRIVACY: the endpoint is public. It exposes only the category, the structured summary
fields (object, problem, severity, setting), timestamps and hashed ids. Never photos,
notes, coordinates, accuracy or citizen ids. Coordinates are used server-side only,
to decide which reports are close enough to link.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from . import embmap
from .deps import DB, render

router = APIRouter(include_in_schema=False)

# Cosine distance under which two same-category reports inside the category radius count as
# "would merge". NEEDS CALIBRATION against real embeddings once the match stage exists.
EMB_MERGE_THRESHOLD = 0.25
SUMMARY_KEYS = ("object", "problem", "severity", "setting")
MIN_ANCHORS_FOR_PROJECTION = 3

_model_cache: dict = {}


def _fit_cached(cats: list[dict]):
    key = hashlib.sha256(b"".join(c["blob"] for c in cats)).hexdigest()
    if _model_cache.get("key") != key:
        vecs = [c["vec"] for c in cats]
        model = embmap.fit(vecs)
        _model_cache.update(key=key, model=model, keep=embmap.keep_factor(model, vecs))
    return _model_cache["model"], _model_cache["keep"]


def parse_summary(text: str | None) -> dict[str, str]:
    """ai_summary is a fixed template; accept JSON or 'key: value' lines. Whitelist keys only."""
    if not text:
        return {}
    data: dict = {}
    try:
        loaded = json.loads(text)
        if isinstance(loaded, dict):
            data = loaded
    except ValueError:
        for line in text.splitlines():
            k, sep, v = line.partition(":")
            if sep:
                data[k.strip().lower()] = v.strip()
    return {k: str(data[k])[:160] for k in SUMMARY_KEYS if data.get(k)}


def _anchor_layout(cats: list[dict]) -> dict[int, tuple[float, float]]:
    """No embeddings yet: place anchors on a ring, one sector per domain, so the page is not empty."""
    domains = sorted({c["domain"] for c in cats})
    out: dict[int, tuple[float, float]] = {}
    for di, d in enumerate(domains):
        members = [c for c in cats if c["domain"] == d]
        for i, c in enumerate(members):
            ang = 2 * math.pi * (di + (i + .5) / len(members) * .8 + .1) / len(domains)
            rad = .55 + .4 * ((i % 3) / 2)
            out[c["id"]] = (math.cos(ang) * rad, math.sin(ang) * rad)
    return out


def build_map(conn: sqlite3.Connection) -> dict:
    cats = [dict(r) for r in conn.execute(
        "SELECT id, domain, name, group_radius_m, embedding FROM categories ORDER BY id")]
    dims = {len(c["embedding"]) // 4 for c in cats if c["embedding"]}
    dim = max(dims) if dims else 0
    embedded = [c for c in cats if c["embedding"] and len(c["embedding"]) // 4 == dim]
    for c in embedded:
        c["blob"], c["vec"] = c["embedding"], embmap.unblob(c["embedding"])
    cat_by_id = {c["id"]: c for c in cats}

    model = None
    keep = 0.1
    if len(embedded) >= MIN_ANCHORS_FOR_PROJECTION:
        model, keep = _fit_cached(embedded)
    layout = _anchor_layout(cats)

    points = []
    for c in cats:
        if model and c in embedded:
            x, y = embmap.project(model, c["vec"])
        else:
            x, y = layout[c["id"]]
        points.append({"id": f"c{c['id']}", "kind": "category", "x": x, "y": y, "category": c["name"],
                       "domain": c["domain"], "label": c["name"], "created_at": None})

    report_rows = conn.execute(
        "SELECT r.id, r.embedding, r.ai_summary, r.category_id, r.created_at, r.lat, r.lng, "
        "EXISTS (SELECT 1 FROM ai_jobs j WHERE j.report_id = r.id AND j.status IN ('queued','running')) AS busy "
        "FROM reports r ORDER BY r.created_at").fetchall()
    geo: dict[str, tuple] = {}
    vecs: dict[str, list[float]] = {}
    for r in report_rows:
        rid = "r" + hashlib.sha256(r["id"].encode()).hexdigest()[:12]
        summ = parse_summary(r["ai_summary"])
        c = cat_by_id.get(r["category_id"])
        p = {"id": rid, "kind": "report", "category": c["name"] if c else None,
             "domain": c["domain"] if c else None,
             "label": summ.get("object") or (c["name"] if c else "New report"),
             "summary": summ, "severity": summ.get("severity"), "created_at": r["created_at"]}
        blob = r["embedding"]
        if model and blob and len(blob) // 4 == dim:
            v = embmap.norm(embmap.unblob(blob))
            p["x"], p["y"] = embmap.project(model, v)
            p["halo"] = math.sqrt(2 * EMB_MERGE_THRESHOLD) * keep
            vecs[rid] = v
            geo[rid] = (r["category_id"], r["lat"], r["lng"])
        elif r["busy"]:
            p.update(x=None, y=None, pending=True)
        else:
            continue
        points.append(p)
    pairs = _pairs(geo, vecs, cat_by_id)

    return {"points": points, "pairs": pairs, "updated_at": datetime.now(timezone.utc).isoformat(),
            "projected": model is not None}


def _pairs(geo: dict, vecs: dict, cat_by_id: dict) -> list[dict]:
    out, ids = [], list(geo)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            cid = geo[a][0]
            if cid is None or cid != geo[b][0] or cid not in cat_by_id:
                continue
            radius = cat_by_id[cid]["group_radius_m"] or 50
            geo_m = embmap.haversine_m(geo[a][1], geo[a][2], geo[b][1], geo[b][2])
            if geo_m > radius:
                continue
            ed = 1 - embmap.dot(vecs[a], vecs[b])
            if ed >= EMB_MERGE_THRESHOLD:
                continue
            closeness = max(0.0, min(1.0, 1 - geo_m / radius, 1 - ed / EMB_MERGE_THRESHOLD))
            out.append({"a": a, "b": b, "geo_m": round(geo_m, 1), "radius_m": radius,
                        "emb_dist": round(ed, 4), "emb_threshold": EMB_MERGE_THRESHOLD,
                        "closeness": round(closeness, 3)})
    return out


@router.get("/map", response_class=HTMLResponse)
def map_page(request: Request) -> HTMLResponse:
    return render(request, "map.html", page="map")


@router.get("/api/embedding-map")
def embedding_map(conn: DB) -> JSONResponse:
    return JSONResponse(build_map(conn), headers={"Cache-Control": "no-store"})
