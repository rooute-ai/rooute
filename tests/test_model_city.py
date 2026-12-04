import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

from app.db import SCHEMA
from app.model_city import load_model_city

SEED = Path(__file__).resolve().parent.parent / "seed"
CITY_DIR = SEED / "model-city"


def rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def departments():
    return rows(CITY_DIR / "departments.csv")


@pytest.fixture(scope="module")
def people():
    return rows(CITY_DIR / "people.csv")


@pytest.fixture(scope="module")
def owners():
    return rows(CITY_DIR / "category_owner.csv")


def test_fifty_departments_three_people_each(departments, people):
    assert len(departments) == 50
    assert len(people) == 150
    counts = Counter(p["department_id"] for p in people)
    assert all(counts[d["id"]] == 3 for d in departments)


def test_people_reference_existing_departments(departments, people):
    ids = {d["id"] for d in departments}
    assert {p["department_id"] for p in people} <= ids


def test_ids_and_emails_unique(departments, people):
    assert len({d["id"] for d in departments}) == len(departments)
    assert len({p["id"] for p in people}) == len(people)
    assert len({p["email"] for p in people}) == len(people)
    assert len({p["name"] for p in people}) == len(people)


def test_parents_exist_and_no_cycles(departments):
    parent = {d["id"]: d["parent_id"] for d in departments}
    for child, p in parent.items():
        assert p == "" or p in parent, f"{child} has unknown parent {p}"
        seen = {child}
        while p:
            assert p not in seen, f"cycle at {child}"
            seen.add(p)
            p = parent[p]


def test_levels_and_kinds_are_valid(departments):
    assert {d["level"] for d in departments} <= {"municipal", "regional", "state", "company", "private_flag"}
    assert {d["kind"] for d in departments} <= {"ticket", "internal_only", "pseudo"}
    assert Counter(d["level"] for d in departments)["municipal"] >= 30


def test_no_real_looking_domains(departments, people):
    for p in people:
        assert p["email"].endswith(".example.invalid")
        assert re.fullmatch(r"[a-z]+\.[a-z]+@[a-z-]+\.auenbrunn\.example\.invalid", p["email"])
    for d in departments:
        assert d["contact_email"].endswith(".example.invalid")
        assert d["contact_phone"].startswith("+00 555 01")


def test_every_department_has_an_accept_reject_person(departments, people):
    for d in departments:
        team = [p for p in people if p["department_id"] == d["id"]]
        assert any(p["can_accept_reject"] == "true" for p in team), d["id"]


def test_registry_staff_are_human_routers(people):
    team = [p for p in people if p["department_id"] == "registry"]
    assert {p["role_kind"] for p in team} == {"human_router"}


def test_every_person_has_job_description(people):
    for p in people:
        assert len(p["job_description"]) > 60 and p["role_title"]
        assert p["role_kind"] in {"head", "case_handler", "dispatcher", "field_lead", "inspector", "human_router"}
        assert p["shift"] in {"office", "rota", "24h"}


def test_boundaries_are_structured_lists(departments):
    for d in departments:
        assert d["description"].endswith(".")
        if d["kind"] == "ticket":
            assert d["handles"] and d["does_not_handle"], d["id"]


def test_every_category_mapped_exactly_once(owners, departments):
    cats = rows(SEED / "categories.csv")
    mapped = [int(o["category_id"]) for o in owners]
    assert sorted(mapped) == sorted(int(c["id"]) for c in cats)
    assert len(mapped) == len(set(mapped)) == 100
    kinds = {d["id"]: d["kind"] for d in departments}
    for o in owners:
        assert kinds[o["department_id"]] == "ticket"
        sec = o["secondary_department_id"]
        assert sec == "" or (sec in kinds and sec != o["department_id"])


def test_every_ticket_department_owns_a_category(departments, owners):
    owned = {o["department_id"] for o in owners}
    for d in departments:
        if d["kind"] == "ticket":
            assert d["id"] in owned, d["id"]
        else:
            assert d["id"] not in owned


def test_routing_examples_land_with_the_right_owner(owners):
    cats = {c["name"]: c["id"] for c in rows(SEED / "categories.csv")}
    owner = {o["category_id"]: o["department_id"] for o in owners}
    assert owner[cats["Pothole"]] == "roads-maint"
    assert owner[cats["Street light out"]] == "lighting"
    assert owner[cats["Overflowing public bin"]] == "waste-coll"
    assert owner[cats["Leaking fire hydrant"]] == "water-supply"
    assert owner[cats["Fallen power line"]] == "power"


def test_city_json_is_fictional_and_small():
    city = json.loads((CITY_DIR / "city.json").read_text())
    assert city["fictional"] is True
    assert 8000 <= city["population"] <= 12000
    assert 2 <= len(city["districts"]) <= 4
    box = city["bounding_box"]
    assert box["south"] < city["centre"]["lat"] < box["north"]
    assert box["west"] < city["centre"]["lng"] < box["east"]


def test_loader_fills_departments_and_users(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript(SCHEMA)
    assert load_model_city(conn, CITY_DIR) == (50, 150)
    assert conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0] == 50
    desc = conn.execute("SELECT description FROM departments WHERE id='roads-maint'").fetchone()[0]
    assert "Handles: potholes" in desc and "Does not handle:" in desc
    load_model_city(conn, CITY_DIR)  # idempotent
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 150
