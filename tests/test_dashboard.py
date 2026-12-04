import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import repo
from app.db import connect
from tests.conftest import make_jpeg

PASSWORD = "test-password-123"
DESC = "Street lights, lamp posts and the electrical cabinets that power them."


def login(client):
    client.post("/admin/login", data={"password": PASSWORD}, follow_redirects=False)


@pytest.fixture()
def staff(client):
    """Onboarded admin with two departments, and returns helpers for making reports."""
    login(client)
    client.post("/admin/setup/departments", data={"name": "Public lighting", "contact_email": "l@c.example",
                                                  "description": DESC}, follow_redirects=False)
    client.post("/admin/setup/departments", data={"name": "Waste office", "contact_email": "w@c.example",
                                                  "description": "Bins, dumping and cleaning of public spaces."},
                follow_redirects=False)
    client.post("/admin/setup/finish", follow_redirects=False)
    return client


def submit(client, lat=50.0755, lng=14.4378, notes="x"):
    client.post("/report", data={"lat": str(lat), "lng": str(lng), "accuracy": "10", "notes": notes},
                files={"photo": ("p.jpg", make_jpeg(), "image/jpeg")}, follow_redirects=False)


def db_for(client):
    return connect(client.app.state.settings.db_path)


def first_group(client):
    conn = db_for(client)
    row = conn.execute("SELECT problem_group_id FROM reports ORDER BY created_at LIMIT 1").fetchone()
    conn.close()
    return row[0]


def dept_id(client, name):
    conn = db_for(client)
    row = conn.execute("SELECT id FROM departments WHERE name = ?", (name,)).fetchone()
    conn.close()
    return row[0]


def event(client, group, **data):
    return client.post(f"/admin/tickets/{group}/events", data=data, follow_redirects=False)


# ---------- access ----------

def test_dashboard_needs_sign_in(client):
    assert "Sign in" in client.get("/admin").text
    assert 'type="password"' in client.get("/admin/tickets/00000000-0000-0000-0000-000000000000").text


def test_queue_lists_live_problems_and_filters(staff):
    submit(staff)
    page = staff.get("/admin").text
    assert 'class="queue"' in page
    assert staff.get("/admin?status=with_department").status_code == 200
    assert staff.get("/admin?unsorted=1").status_code == 200


# ---------- events ----------

def test_assign_then_accept_then_close(staff):
    submit(staff)
    g = first_group(staff)
    lighting = dept_id(staff, "Public lighting")

    assert event(staff, g, action="assigned", department_id=lighting).status_code == 303
    page = staff.get(f"/admin/tickets/{g}").text
    assert "Public lighting" in page

    assert event(staff, g, action="accepted", public_note="Crew booked").status_code == 303
    assert repo.tracker_view(db_for(staff), first_report(staff)).status == "with_department"

    assert event(staff, g, action="closed", resolution="fixed", public_note="Lamp replaced").status_code == 303
    assert repo.latest_action(db_for(staff), g) == "closed"


def first_report(client):
    conn = db_for(client)
    row = conn.execute("SELECT id FROM reports ORDER BY created_at LIMIT 1").fetchone()
    conn.close()
    return row[0]


def test_accept_requires_an_assignment(staff):
    submit(staff)
    g = first_group(staff)
    r = event(staff, g, action="accepted")
    assert r.status_code == 400 and "Only an assigned problem" in r.text


def test_assign_requires_a_real_department(staff):
    submit(staff)
    g = first_group(staff)
    r = event(staff, g, action="assigned", department_id="")
    assert r.status_code == 400 and "Choose the department" in r.text


def test_close_requires_resolution_and_public_note(staff):
    submit(staff)
    g = first_group(staff)
    r = event(staff, g, action="closed", resolution="", public_note="")
    assert r.status_code == 400
    assert "Choose how the problem was closed" in r.text
    assert "closing note" in r.text


def test_reopen_only_after_close(staff):
    submit(staff)
    g = first_group(staff)
    r = event(staff, g, action="reopened")
    assert r.status_code == 400 and "Only a closed problem" in r.text
    event(staff, g, action="closed", resolution="duplicate", public_note="Same as another report")
    assert event(staff, g, action="reopened", public_note="Happened again").status_code == 303
    assert repo.latest_action(db_for(staff), g) == "reopened"


def test_reject_records_the_answering_department(staff):
    submit(staff)
    g = first_group(staff)
    lighting = dept_id(staff, "Public lighting")
    event(staff, g, action="assigned", department_id=lighting)
    assert event(staff, g, action="rejected", suggested_next_text="Try the waste office").status_code == 303
    conn = db_for(staff)
    row = conn.execute("SELECT department_id, suggested_next_text FROM problem_events "
                       "WHERE problem_group_id = ? AND action = 'rejected'", (g,)).fetchone()
    conn.close()
    assert row["department_id"] == lighting
    assert row["suggested_next_text"] == "Try the waste office"


def test_merged_problem_cannot_be_acted_on(staff):
    submit(staff)
    submit(staff, lat=50.07551, lng=14.43781)
    conn = db_for(staff)
    groups = [r[0] for r in conn.execute("SELECT problem_group_id FROM reports ORDER BY created_at").fetchall()]
    conn.execute("UPDATE problem_groups SET merged_into_group_id = ? WHERE id = ?", (groups[0], groups[1]))
    conn.commit()
    conn.close()
    r = event(staff, groups[1], action="escalated")
    assert r.status_code == 400 and "merged into another problem" in r.text


# ---------- plan ----------

def test_plan_saves_and_citizen_tracker_shows_it(staff):
    submit(staff)
    g = first_group(staff)
    r = staff.post(f"/admin/tickets/{g}/plan", data={"status_description": "Crew scheduled",
                                                     "plan": "Replace the lamp", "plan_due_at": "2026-12-11"},
                   follow_redirects=False)
    assert r.status_code == 303
    tracker = staff.get(f"/r/{first_report(staff)}").text
    assert "Crew scheduled" in tracker and "Replace the lamp" in tracker


def test_plan_rejects_a_bad_date(staff):
    submit(staff)
    g = first_group(staff)
    r = staff.post(f"/admin/tickets/{g}/plan", data={"plan_due_at": "next week"}, follow_redirects=False)
    assert r.status_code == 400 and "due date" in r.text


# ---------- ranking placeholder ----------

def test_queue_ranks_by_pain_over_effort_plus_cost(staff):
    submit(staff, notes="a")
    submit(staff, lat=50.1, lng=14.5, notes="b")
    rows = repo.queue_rows(db_for(staff))
    scores = [r["score"] for r in rows]
    assert scores == sorted(scores, reverse=True)
    assert all(r["effort"] >= 1 and r["cost"] >= 1 for r in rows)


def test_unassigned_queue_shows_count_reason_and_staff_can_assign(staff):
    submit(staff)
    submit(staff, lat=50.2, lng=14.6)
    conn = db_for(staff)
    g = first_group(staff)
    conn.execute("INSERT INTO problem_events (problem_group_id, action, actor_type, public_note, internal_note) "
                 "VALUES (?, 'escalated', 'ai', 'We are working out which team should handle this.', ?)",
                 (g, '{"source":"llm","reason":"no match in the shortlists"}'))
    conn.commit()
    conn.close()
    page = staff.get("/admin?unsorted=1").text
    assert "Unassigned" in page and "Unsorted" not in page
    assert 'class="big">2</span>' in page  # both groups have no department yet
    assert "llm: no match in the shortlists" in page
    lighting = dept_id(staff, "Public lighting")
    assert event(staff, g, action="assigned", department_id=lighting).status_code == 303
    page = staff.get("/admin?unsorted=1").text
    assert 'class="big">1</span>' in page and "no match in the shortlists" not in page
