"""Load the agreed demo categories (seed/categories.csv) into the categories table."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

CATEGORIES_FILE = "categories.csv"


def load_categories(conn: sqlite3.Connection, seed_dir: Path) -> int:
    path = seed_dir / CATEGORIES_FILE
    if not path.is_file():
        raise FileNotFoundError(f"Seed file missing: {path}")
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    conn.executemany(
        "INSERT INTO categories (id, domain, name, description, default_pain, default_effort, "
        "default_cost, group_radius_m) VALUES (:id, :domain, :name, :description, :pain, :effort, :cost, :radius) "
        "ON CONFLICT(id) DO NOTHING",
        [
            {
                "id": int(r["id"]),
                "domain": r["domain"],
                "name": r["name"],
                "description": r.get("description") or None,
                "pain": int(r["default_pain"]),
                "effort": int(r["default_effort"]),
                "cost": int(r["default_cost"]),
                "radius": int(r["group_radius_m"]),
            }
            for r in rows
        ],
    )
    return len(rows)
