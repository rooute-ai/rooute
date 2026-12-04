"""Optional loader for the fictional model city (seed/model-city/).

Loads only the columns the current schema has: departments (id, name, contact_email,
contact_phone, description) and users (id, department_id, name, email). The description is
built from the structured description/handles/does_not_handle columns so the AI router can
read the boundaries. Level, parent_id, role_title and job_description need a schema decision
(see docs/model-city.md) and are not stored.
"""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def routing_description(row: dict) -> str:
    parts = [row["description"]]
    if row["handles"]:
        parts.append("Handles: " + "; ".join(row["handles"].split(";")) + ".")
    if row["does_not_handle"]:
        parts.append("Does not handle: " + "; ".join(row["does_not_handle"].split(";")) + ".")
    return " ".join(parts)


def load_model_city(conn: sqlite3.Connection, city_dir: Path) -> tuple[int, int]:
    """Insert departments and users; existing ids are left alone. Returns (departments, users)."""
    departments = _rows(city_dir / "departments.csv")
    people = _rows(city_dir / "people.csv")
    conn.executemany(
        "INSERT INTO departments (id, name, contact_email, contact_phone, description) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
        [(d["id"], d["name"], d["contact_email"], d["contact_phone"], routing_description(d)) for d in departments],
    )
    conn.executemany(
        "INSERT INTO users (id, department_id, name, email) VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
        [(p["id"], p["department_id"], p["name"], p["email"]) for p in people],
    )
    return len(departments), len(people)
