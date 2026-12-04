import array
import json
import random

import pytest

from app import embedding_map, embmap
from app.db import connect
from tests.conftest import make_jpeg

DIM = 32
FORBIDDEN = {"lat", "lng", "latitude", "longitude", "notes", "image", "image_path", "photo", "citizen",
             "citizen_id", "accuracy", "accuracy_m", "ai_summary", "embedding"}


def blob(vec):
    return array.array("f", vec).tobytes()


def rand_vec(rnd):
    return [rnd.gauss(0, 1) * (3 if i < 3 else 1) for i in range(DIM)]


def keys_of(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from keys_of(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from keys_of(v)


@pytest.fixture()
def db(client):
    conn = connect(client.app.state.settings.db_path)
    yield conn
    conn.close()


@pytest.fixture()
def embedded_categories(db):
    rnd = random.Random(7)
    vecs = {}
    for (cid,) in db.execute("SELECT id FROM categories").fetchall():
        vecs[cid] = rand_vec(rnd)
        db.execute("UPDATE categories SET embedding = ? WHERE id = ?", (blob(vecs[cid]), cid))
    db.commit()
    return vecs


def post_report(client, lat, lng, notes="secret citizen note"):
    r = client.post("/report", data={"lat": str(lat), "lng": str(lng), "accuracy": "5", "notes": notes},
                    files={"photo": ("p.jpg", make_jpeg(), "image/jpeg")}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return r.headers["location"].rsplit("/", 1)[1]


def embed(db, report_id, vec, category_id, summary=None):
    db.execute("UPDATE reports SET embedding = ?, category_id = ?, ai_summary = ? WHERE id = ?",
               (blob(vec), category_id, json.dumps(summary or {"object": "pothole", "problem": "deep hole",
                                                                  "severity": "high", "setting": "road",
                                                                  "secret": "zzsecretzz"}), report_id))
    db.execute("UPDATE ai_jobs SET status = 'done' WHERE report_id = ?", (report_id,))
    db.commit()


def test_empty_state_shows_anchors(client):
    page = client.get("/map")
    assert page.status_code == 200 and "Waiting for the first report" in page.text
    data = client.get("/api/embedding-map").json()
    assert data["projected"] is False and data["pairs"] == []
    assert len(data["points"]) == 100 and all(p["kind"] == "category" for p in data["points"])
    assert all(isinstance(p["x"], float) and isinstance(p["y"], float) for p in data["points"])
    assert data["updated_at"]


def test_pending_report_shows_ai_is_reading(client):
    post_report(client, 50.0, 14.0)
    pts = client.get("/api/embedding-map").json()["points"]
    pending = [p for p in pts if p["kind"] == "report"]
    assert len(pending) == 1 and pending[0]["pending"] is True and pending[0]["x"] is None


def test_projection_stable_between_polls_and_refits_on_new_report(client, db, embedded_categories):
    rnd = random.Random(3)
    embed(db, post_report(client, 50.0, 14.0), rand_vec(rnd), 1)
    one = client.get("/api/embedding-map").json()
    again = client.get("/api/embedding-map").json()
    pos = lambda d: {p["id"]: (p["x"], p["y"]) for p in d["points"]}
    assert pos(one) == pos(again) and one["projected"] is True      # same data, same picture
    for i in range(8):                                               # crosses REPORTS_ONLY_FROM
        embed(db, post_report(client, 50.1 + i * .01, 14.0), rand_vec(rnd), 2)
    grown = client.get("/api/embedding-map").json()
    assert len([p for p in grown["points"] if p["kind"] == "report"]) == 9
    assert grown["points"] and all(isinstance(p["x"], float) for p in grown["points"])
    assert pos(grown) == pos(client.get("/api/embedding-map").json())


def test_halo_scale_clamped_and_measured():
    assert embedding_map.clamp_halo_scale(None) == embedding_map.HALO_FALLBACK_SCALE
    assert embedding_map.clamp_halo_scale(1e6) == embedding_map.HALO_MAX_SCALE
    assert embedding_map.clamp_halo_scale(0.0001) == embedding_map.HALO_MIN_SCALE
    assert embedding_map.measure_halo_scale({}, {}) == embedding_map.HALO_FALLBACK_SCALE
    v = {"a": [1.0, 0.0], "b": [0.0, 1.0]}                           # cosine distance 1
    assert embedding_map.measure_halo_scale({"a": (0, 0), "b": (0.5, 0)}, v) == 0.5


def test_halo_radius_in_response(client, db, embedded_categories):
    data = client.get("/api/embedding-map").json()
    assert data["halo_radius"] == pytest.approx(
        embedding_map.EMB_MERGE_THRESHOLD * embedding_map.HALO_FALLBACK_SCALE)
    assert all("halo" not in p for p in data["points"])


def test_privacy_no_forbidden_keys_or_values(client, db, embedded_categories):
    rid = post_report(client, 50.0123, 14.0456, notes="my-private-note-xyz")
    embed(db, rid, embedded_categories[1], 1)
    resp = client.get("/api/embedding-map")
    assert not FORBIDDEN & set(keys_of(resp.json()))
    for needle in ("my-private-note-xyz", "50.0123", "14.0456", ".jpg", "zzsecretzz", rid):
        assert needle not in resp.text
    report = next(p for p in resp.json()["points"] if p["kind"] == "report")
    assert report["summary"] == {"object": "pothole", "problem": "deep hole", "severity": "high", "setting": "road"}
    assert report["id"].startswith("r") and len(report["id"]) == 13


def test_pairs_need_close_geo_and_close_embedding(client, db, embedded_categories):
    cid = 1
    radius = db.execute("SELECT group_radius_m FROM categories WHERE id = ?", (cid,)).fetchone()[0]
    base = embedded_categories[cid]
    rnd = random.Random(5)
    near_vec = [x + rnd.gauss(0, .01) for x in base]
    a = post_report(client, 50.0, 14.0)
    b = post_report(client, 50.00002, 14.00002)   # ~3 m away
    far = post_report(client, 50.05, 14.05)       # ~6 km away, same text
    other = post_report(client, 50.00002, 14.0)   # close, but a different meaning
    for rid, vec in ((a, base), (b, near_vec), (far, near_vec), (other, rand_vec(rnd))):
        embed(db, rid, vec, cid)
    data = client.get("/api/embedding-map").json()
    ids = {p["id"] for p in data["points"] if p["kind"] == "report"}
    assert len(ids) == 4 and len(data["pairs"]) == 1
    pair = data["pairs"][0]
    assert pair["geo_m"] < radius and pair["radius_m"] == radius
    assert pair["emb_dist"] < embedding_map.EMB_MERGE_THRESHOLD
    assert 0 < pair["closeness"] <= 1
    assert set(pair) == {"a", "b", "geo_m", "radius_m", "emb_dist", "emb_threshold", "closeness"}


def test_pairs_never_cross_categories(client, db, embedded_categories):
    base = embedded_categories[1]
    a, b = post_report(client, 50.0, 14.0), post_report(client, 50.00001, 14.0)
    embed(db, a, base, 1)
    embed(db, b, base, 2)
    assert client.get("/api/embedding-map").json()["pairs"] == []


def test_embmap_self_check_deterministic():
    rnd = random.Random(1)
    base = [rand_vec(rnd) for _ in range(20)]
    m1, m2 = embmap.fit(base), embmap.fit(base)
    extra = rand_vec(rnd)
    assert embmap.project(m1, extra) == embmap.project(m2, extra)
