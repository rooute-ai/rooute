"""Derived rules from docs/database.md, checked directly against the schema."""

import uuid

import pytest

from app import repo
from app.db import connect, init_db
from app.seed import load_categories
from pathlib import Path

SEED = Path(__file__).resolve().parents[1] / "seed"


@pytest.fixture()
def conn(tmp_path):
    path = tmp_path / "rooute.sqlite3"
    init_db(path)
    c = connect(path)
    load_categories(c, SEED)
    c.commit()
    yield c
    c.close()


def new_report(conn, citizen=None):
    citizen = repo.ensure_citizen(conn, citizen)
    rid = repo.create_report(conn, citizen, "photo.jpg", 50.0, 14.4, 10.0, "notes")
    conn.commit()
    return rid


def group_of(conn, report_id):
    return conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (report_id,)).fetchone()[0]


def add_event(conn, group_id, action, public_note=None, department_id=None):
    conn.execute(
        "INSERT INTO problem_events (problem_group_id, action, actor_type, public_note, department_id) "
        "VALUES (?, ?, 'system', ?, ?)",
        (group_id, action, public_note, department_id),
    )
    conn.commit()


def test_seed_has_100_categories_in_10_domains(conn):
    total = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    domains = conn.execute("SELECT COUNT(DISTINCT domain) FROM categories").fetchone()[0]
    assert total == 100 and domains == 10


def test_new_report_starts_its_own_group_with_created_event(conn):
    rid = new_report(conn)
    gid = group_of(conn, rid)
    assert repo.latest_action(conn, gid) == "created"
    assert repo.public_status("created") == "looking_for_owner"
    jobs = conn.execute("SELECT kind FROM ai_jobs WHERE report_id = ?", (rid,)).fetchall()
    assert [j["kind"] for j in jobs] == ["describe"]


def test_status_follows_latest_event(conn):
    rid = new_report(conn)
    gid = group_of(conn, rid)
    add_event(conn, gid, "assigned")
    assert repo.public_status(repo.latest_action(conn, gid)) == "looking_for_owner"
    assert repo.tracker_view(conn, rid).status_label == "Assigned to a team"  # assigned is not "looking for an owner"
    add_event(conn, gid, "accepted", public_note="Accepted by the lighting team")
    assert repo.tracker_view(conn, rid).status == "with_department"
    add_event(conn, gid, "closed", public_note="Fixed")
    assert repo.tracker_view(conn, rid).status == "closed"


def test_merged_report_follows_chain_and_counts_together(conn):
    older = new_report(conn)
    newer = new_report(conn)
    older_group = group_of(conn, older)
    newer_group = group_of(conn, newer)
    conn.execute("UPDATE problem_groups SET merged_into_group_id = ?, merged_at = datetime('now') WHERE id = ?",
                 (older_group, newer_group))
    conn.commit()
    add_event(conn, older_group, "accepted", public_note="We have this")

    assert repo.chain_end(conn, newer_group) == older_group
    view = repo.tracker_view(conn, newer)
    assert view.status == "with_department"
    assert view.report_count == 2


def test_closed_and_merged_groups_leave_the_queue(conn):
    a = new_report(conn)
    b = new_report(conn)
    ga, gb = group_of(conn, a), group_of(conn, b)
    queue = {r["problem_group_id"] for r in conn.execute("SELECT problem_group_id FROM problem_queue")}
    assert {ga, gb} <= queue

    conn.execute("UPDATE problem_groups SET merged_into_group_id = ? WHERE id = ?", (ga, gb))
    conn.commit()
    queue = {r["problem_group_id"] for r in conn.execute("SELECT problem_group_id FROM problem_queue")}
    assert gb not in queue and ga in queue

    add_event(conn, ga, "closed", public_note="Fixed")
    queue = {r["problem_group_id"] for r in conn.execute("SELECT problem_group_id FROM problem_queue")}
    assert ga not in queue


def test_reopened_group_is_live_again(conn):
    rid = new_report(conn)
    gid = group_of(conn, rid)
    add_event(conn, gid, "closed")
    add_event(conn, gid, "reopened")
    assert repo.tracker_view(conn, rid).status == "looking_for_owner"
    queue = {r["problem_group_id"] for r in conn.execute("SELECT problem_group_id FROM problem_queue")}
    assert gid in queue


def test_event_actions_are_checked_by_schema(conn):
    rid = new_report(conn)
    gid = group_of(conn, rid)
    with pytest.raises(Exception):
        conn.execute("INSERT INTO problem_events (problem_group_id, action, actor_type) VALUES (?, 'teleported', 'system')",
                     (gid,))
