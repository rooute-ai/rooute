import json
import struct

import pytest

from app import repo
from tests.test_dashboard import db_for, event, staff, submit  # noqa: F401 (staff fixture)

ZERO = "00000000-0000-0000-0000-000000000000"


def two_groups(client, cat_a=None, cat_b=None):
    submit(client, notes="a")
    submit(client, lat=50.5, lng=14.9, notes="b")
    conn = db_for(client)
    gs = [r[0] for r in conn.execute("SELECT problem_group_id FROM reports ORDER BY created_at").fetchall()]
    if cat_a is not None:
        conn.execute("UPDATE problem_groups SET category_id = ? WHERE id = ?", (cat_a, gs[0]))
        conn.execute("UPDATE problem_groups SET category_id = ? WHERE id = ?", (cat_b, gs[1]))
        conn.commit()
    conn.close()
    return gs


def third_group(client):
    submit(client, lat=51.0, lng=15.0, notes="c")
    conn = db_for(client)
    g = conn.execute("SELECT problem_group_id FROM reports ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    conn.close()
    return g


def merge(client, src, into, reason="same lamp"):
    return client.post(f"/admin/api/groups/{src}/merge", json={"into": into, "reason": reason})


def test_merge_happy_path_and_event(staff):
    a, b = two_groups(staff)
    r = merge(staff, b, a)
    assert r.status_code == 200 and r.json()["cross_category"] is False
    conn = db_for(staff)
    g = conn.execute("SELECT * FROM problem_groups WHERE id = ?", (b,)).fetchone()
    assert g["merged_into_group_id"] == a and g["merged_at"] and g["merge_distance"] is None
    ev = conn.execute("SELECT * FROM problem_events WHERE problem_group_id = ? AND action = 'merged'", (a,)).fetchone()
    assert ev["actor_type"] == "user"
    assert ev["public_note"] == "Another report of the same problem was added."
    assert json.loads(ev["internal_note"]) == {"source": "manual", "from_group": b, "reason": "same lamp",
                                               "cross_category": False}
    assert repo.latest_action(conn, a) == "created"  # the merged event does not change status


def test_counts_follow_the_merge(staff):
    a, b = two_groups(staff)
    before = repo.queue_counts(db_for(staff))
    merge(staff, b, a)
    conn = db_for(staff)
    after = repo.queue_counts(conn)
    assert before["all"] == 2 and after["all"] == 1 and after["reports"] == 2
    row = repo.queue_rows(conn)[0]
    assert row["problem_group_id"] == a and row["reports"] == 2
    assert len(repo.ticket(conn, a)["reports"]) == 2
    assert "Add to group" in staff.get("/admin").text
    assert "Report added" in staff.get(f"/admin/tickets/{a}").text


def test_merge_self_missing_cycle_closed(staff):
    a, b = two_groups(staff)
    assert merge(staff, a, a).status_code == 400
    assert merge(staff, a, ZERO).status_code == 404
    assert merge(staff, ZERO, a).status_code == 404
    assert merge(staff, b, a).status_code == 200
    assert merge(staff, a, b).status_code == 409  # b is merged away: not live, would be a cycle
    assert merge(staff, b, a).status_code == 409  # already merged
    c = third_group(staff)
    event(staff, c, action="closed", resolution="fixed", public_note="done")
    assert merge(staff, a, c).status_code == 409
    assert merge(staff, c, a).status_code == 409


def test_cross_category_flag(staff):
    conn = db_for(staff)
    for i in (1, 2):
        conn.execute("INSERT INTO categories (domain, name, default_pain, default_effort, default_cost, "
                     "group_radius_m) VALUES ('d', ?, 5, 2, 2, 20)", (f"cat{i}",))
    conn.commit()
    cats = [r[0] for r in conn.execute("SELECT id FROM categories ORDER BY id DESC LIMIT 2").fetchall()]
    conn.close()
    a, b = two_groups(staff, cats[0], cats[1])
    assert merge(staff, b, a).json()["cross_category"] is True


def test_merge_endpoints_need_sign_in(client):
    assert client.post(f"/admin/api/groups/{ZERO}/merge", json={"into": ZERO}).status_code == 401
    assert client.get(f"/admin/api/groups/{ZERO}/candidates").status_code == 401


def test_candidates_rank_by_embedding_then_oldest(staff):
    a, b = two_groups(staff)
    c = third_group(staff)
    conn = db_for(staff)
    conn.execute("UPDATE problem_groups SET embedding = ? WHERE id = ?", (struct.pack("<3f", 1, 0, 0), c))
    conn.execute("UPDATE problem_groups SET embedding = ? WHERE id = ?", (struct.pack("<3f", 0, 1, 0), a))
    conn.execute("UPDATE problem_groups SET embedding = ? WHERE id = ?", (struct.pack("<3f", 1, 0.1, 0), b))
    conn.commit()
    ids = [x["id"] for x in staff.get(f"/admin/api/groups/{c}/candidates").json()["candidates"]]
    assert ids == [b, a]
    conn.execute("UPDATE problem_groups SET embedding = NULL")
    conn.commit()
    ids = [x["id"] for x in staff.get(f"/admin/api/groups/{c}/candidates").json()["candidates"]]
    assert ids == [a, b]  # no embeddings: oldest first


# ---------- spam review ----------

def test_review_tab_degrades_without_columns(staff):
    conn = db_for(staff)  # the AI worker adds these columns at startup; simulate a DB that never had them
    conn.execute("ALTER TABLE reports DROP COLUMN verdict")
    conn.execute("ALTER TABLE reports DROP COLUMN verdict_detail")
    conn.commit()
    r = staff.get("/admin/review")
    assert r.status_code == 200 and "not available" in r.text
    submit(staff)
    assert len(repo.queue_rows(db_for(staff))) == 1
    assert staff.post(f"/admin/review/{ZERO}/release").status_code == 404


def test_review_tab_with_columns(staff):
    conn = db_for(staff)  # verdict columns already exist (added by the AI worker's ensure_columns)
    submit(staff, notes="spam?")
    rid = conn.execute("SELECT id FROM reports").fetchone()[0]
    conn.execute("UPDATE reports SET verdict = 'suspect', verdict_detail = 'looks fake'")
    conn.commit()
    rows = repo.queue_rows(conn)
    assert len(rows) == 1 and rows[0]["needs_look"] and repo.queue_counts(conn)["all"] == 1
    assert "Needs a look" in staff.get("/admin").text
    page = staff.get("/admin/review").text
    assert "looks fake" in page and "Release" in page and "Confirm spam" in page
    jobs = conn.execute("SELECT COUNT(*) FROM ai_jobs").fetchone()[0]
    assert staff.post(f"/admin/review/{rid}/release", follow_redirects=False).status_code == 303
    assert conn.execute("SELECT verdict FROM reports").fetchone()[0] == "ok"
    assert conn.execute("SELECT COUNT(*) FROM ai_jobs").fetchone()[0] == jobs + 1
    assert len(repo.queue_rows(conn)) == 1
    conn.execute("UPDATE reports SET verdict = 'suspect'")
    conn.commit()
    staff.post(f"/admin/review/{rid}/spam", follow_redirects=False)
    assert conn.execute("SELECT verdict FROM reports").fetchone()[0] == "spam"


def test_review_needs_sign_in(client):
    assert 'type="password"' in client.get("/admin/review").text


# ---------- low priority wording and appeal ----------

def gated(client, legacy=False):
    submit(client, notes="junk")
    conn = db_for(client)
    rid, gid = conn.execute("SELECT id, problem_group_id FROM reports").fetchone()
    note = "Closed as spam: this report did not show a real problem for the municipality." if legacy \
        else repo.LOW_PRIORITY_NOTE
    conn.execute("UPDATE reports SET verdict = 'spam'")
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, resolution, actor_type, public_note, internal_note) "
        "VALUES (?, 'closed', 'not_found', 'ai', ?, '{\"source\":\"gate\"}')", (gid, note))
    conn.commit()
    return conn, rid, gid


@pytest.mark.parametrize("legacy", [False, True])
def test_citizen_never_reads_spam(staff, legacy):
    conn, rid, _ = gated(staff, legacy)
    for text in (staff.get(f"/r/{rid}").text, staff.get(f"/r/{rid}.json").text):
        assert "spam" not in text.lower()
        assert "low priority" in text.lower()
    assert "Appeal" in staff.get(f"/r/{rid}").text


def test_appeal_happy_path_queue_review_and_decisions(staff):
    conn, rid, gid = gated(staff)
    assert repo.queue_rows(conn) == []
    jobs = conn.execute("SELECT COUNT(*) FROM ai_jobs").fetchone()[0]
    r = staff.post(f"/r/{rid}/appeal", data={"reason": "it is a real pothole"}, follow_redirects=False)
    assert r.status_code == 303
    assert conn.execute("SELECT COUNT(*) FROM ai_jobs").fetchone()[0] == jobs  # nothing can re-close it
    assert conn.execute("SELECT verdict FROM reports").fetchone()[0] == "suspect"
    assert conn.execute("SELECT COUNT(*) FROM problem_queue").fetchone()[0] == 1  # re-entered; staff see it in review
    d = staff.get(f"/r/{rid}.json").json()
    assert d["status_label"] == "Appeal under review" and d["appealable"] is False
    assert "Appeal received" in d["journey"][-1]["text"]
    page = staff.get("/admin/review").text
    assert "appealed" in page and "it is a real pothole" in page
    staff.post(f"/admin/review/{rid}/spam", follow_redirects=False)  # staff keeps it low priority
    assert conn.execute("SELECT COUNT(*) FROM problem_queue").fetchone()[0] == 0
    assert staff.post(f"/r/{rid}/appeal").status_code == 409
    assert "spam" not in staff.get(f"/r/{rid}.json").text.lower()


def test_appeal_accepted_by_release(staff):
    conn, rid, gid = gated(staff)
    staff.post(f"/r/{rid}/appeal")
    jobs = conn.execute("SELECT COUNT(*) FROM ai_jobs WHERE kind = 'summarize'").fetchone()[0]
    staff.post(f"/admin/review/{rid}/release", follow_redirects=False)
    assert conn.execute("SELECT COUNT(*) FROM ai_jobs WHERE kind = 'summarize'").fetchone()[0] == jobs + 1
    assert conn.execute("SELECT COUNT(*) FROM problem_queue").fetchone()[0] == 1
    assert len(repo.queue_rows(conn)) == 1  # released: visible in the staff queue again


def test_double_appeal_rejected(staff):
    conn, rid, gid = gated(staff)
    assert staff.post(f"/r/{rid}/appeal", follow_redirects=False).status_code == 303
    assert staff.post(f"/r/{rid}/appeal").status_code == 409
    assert conn.execute("SELECT COUNT(*) FROM problem_events WHERE action = 'reopened'").fetchone()[0] == 1


def test_appeal_on_normal_report_rejected(staff):
    submit(staff, notes="fine")
    rid = db_for(staff).execute("SELECT id FROM reports").fetchone()[0]
    assert staff.post(f"/r/{rid}/appeal").status_code == 409
    assert staff.post(f"/r/{ZERO}/appeal").status_code == 404


def test_spam_group_hidden_from_queue(staff):
    submit(staff)
    conn = db_for(staff)
    conn.execute("UPDATE reports SET verdict = 'spam'")
    conn.commit()
    assert repo.queue_rows(conn) == [] and repo.queue_counts(conn)["all"] == 0
