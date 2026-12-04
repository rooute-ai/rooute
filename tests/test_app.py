import json

import pytest
import io

from PIL import Image

from app.glyph import glyph_svg
from app.images import InvalidImage, save_report_image
from app.bootstrap import hash_password, verify_password
from tests.conftest import make_jpeg

VALID_FORM = {"lat": "50.0755", "lng": "14.4378", "accuracy": "12", "notes": "Pothole"}


def post_report(client, photo=None, **overrides):
    data = {**VALID_FORM, **overrides}
    files = {"photo": ("p.jpg", photo if photo is not None else make_jpeg(), "image/jpeg")}
    return client.post("/report", data=data, files=files, follow_redirects=False)


def test_form_renders(client):
    r = client.get("/report")
    assert r.status_code == 200
    assert 'id="report-form"' in r.text
    assert "leaflet.js" in r.text


def test_valid_report_redirects_to_tracker_and_sets_citizen_cookie(client):
    r = post_report(client)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/r/")
    assert "rouute_citizen" in r.cookies or "rouute_citizen" in client.cookies
    tracker = client.get(r.headers["location"])
    assert tracker.status_code == 200
    assert "Looking for an owner" in tracker.text


def test_report_appears_on_my_page_for_same_device(client):
    r = post_report(client)
    page = client.get("/my")
    assert r.headers["location"] in page.text or r.headers["location"].split("/r/")[1] in page.text


def test_report_without_photo_needs_notes(client):
    r = client.post("/report", data={**VALID_FORM, "notes": ""}, files={"photo": ("", b"", "application/octet-stream")})
    assert r.status_code == 400
    assert "photo or describe the problem" in r.text


def test_report_without_photo_is_accepted_with_notes(client):
    r = client.post("/report", data=VALID_FORM, files={"photo": ("", b"", "application/octet-stream")},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get(r.headers["location"])
    assert page.status_code == 200 and "Pothole" in page.text


def test_missing_location_is_rejected(client):
    r = post_report(client, lat="", lng="")
    assert r.status_code == 400
    assert "location" in r.text.lower()


def test_imprecise_location_is_rejected(client):
    r = post_report(client, accuracy="800")
    assert r.status_code == 400
    assert "imprecise" in r.text


def test_non_image_upload_is_rejected(client):
    r = client.post("/report", data=VALID_FORM,
                    files={"photo": ("p.txt", b"not an image", "text/plain")})
    assert r.status_code == 400


def test_unknown_tracker_slug_is_404(client):
    assert client.get("/r/doesnotexist").status_code == 404
    assert client.get("/r/../../etc").status_code == 404


def test_uploaded_photo_has_exif_stripped(client, tmp_path):
    r = post_report(client, photo=make_jpeg(exif_gps=True))
    slug = r.headers["location"].split("/r/")[1]
    row = client.get(f"/r/{slug}").text
    name = row.split('/media/')[1].split('"')[0]
    served = client.get(f"/media/{name}")
    assert served.status_code == 200
    img = Image.open(io.BytesIO(served.content))
    assert 0x8825 not in img.getexif()


def test_media_rejects_path_traversal(client):
    assert client.get("/media/..%2Fqr.png").status_code == 404
    assert client.get("/media/abc.jpg").status_code == 404


def test_save_report_image_rejects_non_photo(tmp_path):
    try:
        save_report_image(b"garbage", tmp_path)
    except InvalidImage:
        return
    raise AssertionError("expected InvalidImage")


def test_glyph_is_deterministic_and_svg():
    assert glyph_svg("abc123") == glyph_svg("abc123")
    assert glyph_svg("abc123").startswith("<svg")


def test_password_hash_roundtrip():
    stored = hash_password("correct horse")
    assert verify_password("correct horse", stored)
    assert not verify_password("wrong", stored)


def test_admin_login_flow(client):
    assert "Sign in" in client.get("/admin").text
    bad = client.post("/admin/login", data={"password": "nope"})
    assert bad.status_code == 401
    good = client.post("/admin/login", data={"password": "test-password-123"}, follow_redirects=False)
    assert good.status_code == 303
    # Not onboarded yet, so the admin is sent to setup.
    page = client.get("/admin")
    assert "Set up" in page.text


def test_admin_reports_hidden_without_login(client):
    post_report(client)
    assert "Sign in" in client.get("/admin").text


def test_heic_upload_is_converted_to_jpeg_when_supported(client):
    import pytest
    from app.images import HEIC_AVAILABLE
    if not HEIC_AVAILABLE:
        pytest.skip("pillow-heif not loadable on this machine (runs in the container)")
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 90, 90)).save(buf, "HEIF")
    r = post_report(client, photo=buf.getvalue())
    assert r.status_code == 303
# ---------- Live tracker JSON ----------

def _db(client):
    from app.db import connect
    return connect(client.app.state.settings.db_path)


def _new_report(client) -> str:
    return post_report(client).headers["location"].split("/r/")[1]


def _group_id(conn, rid):
    return conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (rid,)).fetchone()[0]


def _set_jobs(client, rid, jobs):
    """jobs: list of (kind, status), created in order after clearing the report's jobs."""
    conn = _db(client)
    conn.execute("DELETE FROM ai_jobs WHERE report_id = ?", (rid,))
    gid = _group_id(conn, rid)
    for i, (kind, status) in enumerate(jobs):
        conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, status, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (f"job{i}-{rid}", rid, gid, kind, status, f"2026-01-01T00:00:0{i}Z"))
    conn.commit()
    conn.close()


def test_tracker_json_shape_and_headers(client):
    rid = _new_report(client)
    r = client.get(f"/r/{rid}.json")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["etag"]
    body = r.json()
    assert set(body) == {"status", "status_label", "status_description", "plan", "plan_due_at", "report_count",
                         "category", "ai_read", "pending", "stage", "low_priority", "appealable", "journey",
                         "version"}
    assert body["status"] == "looking_for_owner"
    assert body["report_count"] == 1
    assert body["category"] is None and body["ai_read"] is None
    assert body["pending"] is True and body["stage"] == "describing"


def test_tracker_json_unknown_is_404(client):
    assert client.get("/r/00000000-0000-4000-8000-000000000000.json").status_code == 404
    assert client.get("/r/not-a-uuid.json").status_code == 404


def test_tracker_json_304_on_same_version(client):
    rid = _new_report(client)
    r = client.get(f"/r/{rid}.json")
    again = client.get(f"/r/{rid}.json", headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-control"] == "no-store"
    _set_jobs(client, rid, [("triage", "queued")])
    changed = client.get(f"/r/{rid}.json", headers={"If-None-Match": r.headers["etag"]})
    assert changed.status_code == 200 and changed.json()["stage"] == "checking"


@pytest.mark.parametrize("jobs,pending,stage", [
    ([("describe", "queued")], True, "describing"),
    ([("describe", "done"), ("triage", "running")], True, "checking"),
    ([("describe", "done"), ("triage", "done"), ("route", "queued")], True, "routing"),
    ([("summarize", "running")], True, "summarising"),
    ([("embed", "queued")], True, "embedding"),
    ([("describe", "done"), ("embed", "done"), ("route", "done")], False, "done"),
    ([], False, "done"),
])
def test_tracker_json_pending_and_stage(client, jobs, pending, stage):
    rid = _new_report(client)
    _set_jobs(client, rid, jobs)
    body = client.get(f"/r/{rid}.json").json()
    assert (body["pending"], body["stage"]) == (pending, stage)


def test_tracker_json_shows_category_ai_read_and_journey(client):
    rid = _new_report(client)
    conn = _db(client)
    cat = conn.execute("SELECT id, name FROM categories LIMIT 1").fetchone()
    summary = {"object": "pothole", "problem": "deep hole", "severity": "high", "setting": "road",
               "internal_note": "secret", "embedding": [0.1]}
    conn.execute("UPDATE reports SET category_id = ?, ai_summary = ? WHERE id = ?",
                 (cat["id"], json.dumps(summary), rid))
    conn.execute("INSERT INTO problem_events (problem_group_id, action, actor_type, public_note, internal_note) "
                 "VALUES (?, 'escalated', 'ai', 'Sent to a human', 'hidden reasoning')", (_group_id(conn, rid),))
    conn.commit()
    conn.close()
    body = client.get(f"/r/{rid}.json").json()
    assert body["category"] == cat["name"]
    assert body["ai_read"] == {"object": "pothole", "problem": "deep hole", "severity": "high", "setting": "road"}
    assert [j["text"] for j in body["journey"]] == ["Sent to a human"]


def test_tracker_json_leaks_nothing_internal(client):
    rid = _new_report(client)
    conn = _db(client)
    conn.execute("UPDATE reports SET ai_vision = ?, ai_summary = ? WHERE id = ?",
                 ('{"kind":"pothole","real_problem":0.97,"severity":"high"}',
                  '{"object":"a","problem":"b","severity":"c","setting":"d","verdict":"spam"}', rid))
    conn.commit()
    conn.close()
    body = client.get(f"/r/{rid}.json").json()
    text = json.dumps(body)
    for forbidden in ("internal_note", "verdict", "citizen_id", "image_sha256", "real_problem", "kind_p",
                      "lat", "lng", "50.0755", "14.4378", "image_path", "ai_vision"):
        assert forbidden not in text
    assert body["ai_read"] == {"object": "a", "problem": "b", "severity": "c", "setting": "d"}


def test_tracker_html_still_renders_journey_server_side(client):
    rid = _new_report(client)
    conn = _db(client)
    conn.execute("INSERT INTO problem_events (problem_group_id, action, actor_type, public_note) "
                 "VALUES (?, 'escalated', 'ai', 'Passed to a person')", (_group_id(conn, rid),))
    conn.commit()
    conn.close()
    html = client.get(f"/r/{rid}").text
    assert "Passed to a person" in html
    assert "Looking for an owner" in html
    assert "/static/js/tracker.js" in html and f"/r/{rid}.json" in html


def test_qr_modal_script_is_on_pages_and_map(client):
    assert "/static/js/qr-modal.js" in client.get("/report").text
    assert "/static/js/qr-modal.js" in client.get("/map").text
    assert client.get("/static/js/qr-modal.js").status_code == 200
