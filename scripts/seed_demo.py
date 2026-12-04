"""Seed ~30 demo reports through the real POST /report path (in-process test client).

NEVER point this at a shared or running stack by accident. It writes to whatever database
ROUUTE_DATA_DIR selects, so use a scratch directory:

    ROUUTE_DATA_DIR=/tmp/rouute-demo TURNSTILE_SECRET_KEY= ADMIN_PASSWORD=demo uv run python scripts/seed_demo.py

Reports are queued for the AI worker as usual. All of them belong to one citizen; the exact
cleanup command is printed at the end. Re-running adds a new batch under a new citizen.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("TURNSTILE_SECRET_KEY", "")
os.environ.setdefault("TURNSTILE_SITE_KEY", "")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app.main import app  # noqa: E402

NOTES = [
    "Huge pothole on the main road, my tyre got damaged yesterday",
    "Big pothole in the middle of the lane near the tram stop",
    "Pothole outside the bakery, cars swerve around it",
    "Street light has been out for a week on our street, very dark at night",
    "Lamp post flickering all evening and buzzing loudly",
    "Overflowing rubbish bin at the park entrance, bags everywhere",
    "Trash bins overflowing next to the bus stop, smells terrible",
    "Illegal dumping: old mattress and furniture left behind the shops",
    "Water leaking from a burst pipe onto the pavement, small river forming",
    "Fire hydrant leaking water on the corner",
    "Storm drain is clogged, big puddle every time it rains",
    "Playground swing broken, chain snapped, kids could get hurt",
    "Park bench vandalised with graffiti and one slat missing",
    "Fallen tree branch blocking the footpath in the park after the storm",
    "Overgrown grass and bushes hiding the pedestrian crossing sign",
    "Traffic light stuck on red at the crossing, long queues",
    "Road sign knocked over by a lorry, lying on the verge",
    "Faded zebra crossing markings, dangerous near the school",
    "Broken paving stones on the sidewalk, my mother nearly fell",
    "Bus shelter glass smashed, sharp pieces on the ground",
    "Abandoned car without plates parked for months in front of our house",
    "Car parked across the pavement, wheelchair users cannot pass",
    "Dead rat near the restaurant bins, hygiene issue",
    "Graffiti all over the underpass wall",
    "Public toilet at the square is locked and filthy",
]

# (index of original, reworded text, lat offset, lng offset). ~3 m away = near-duplicate that
# should link once embedded; the last one is the same text ~6 km away: must show NO link.
DUPES = [
    (0, "Large pothole on main road, damaged my tyre yesterday", .00003, .00002),
    (3, "Street lamp on our street dead for a week, really dark at night", .00002, -.00003),
    (11, "Broken swing at the playground, chain snapped, children at risk", -.00003, .00002),
    (5, "Rubbish bin overflowing at park entrance, bags all over the place", .00002, .00003),
    (0, "Huge pothole on the main road, my tyre got damaged yesterday!", .04, .07),
]


def jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 120, 120)).save(buf, "JPEG")
    return buf.getvalue()


def main() -> None:
    jobs = [(n, 50.08 + (i % 5) * .002, 14.43 + (i % 7) * .002) for i, n in enumerate(NOTES)]
    jobs += [(t, 50.08 + (i % 5) * .002 + a, 14.43 + (i % 7) * .002 + b) for i, t, a, b in DUPES]
    photo = jpeg()
    with TestClient(app, base_url="http://localhost") as client:
        db_path = app.state.settings.db_path
        for notes, lat, lng in jobs:
            r = client.post("/report", data={"lat": f"{lat:.5f}", "lng": f"{lng:.5f}", "accuracy": "10", "notes": notes},
                            files={"photo": ("p.jpg", photo, "image/jpeg")}, follow_redirects=False)
            assert r.status_code == 303, r.text
        citizen = client.cookies.get("rouute_citizen")
    print(f"seeded {len(jobs)} reports for citizen {citizen} in {db_path}")
    q = f"citizen_id='{citizen}'"
    print("cleanup (run against the same data dir):")
    print(f"  sqlite3 {db_path} \"PRAGMA foreign_keys=OFF;"
          f" DELETE FROM ai_jobs WHERE report_id IN (SELECT id FROM reports WHERE {q});"
          f" DELETE FROM problem_events WHERE problem_group_id IN (SELECT problem_group_id FROM reports WHERE {q});"
          f" DELETE FROM problem_groups WHERE id IN (SELECT problem_group_id FROM reports WHERE {q});"
          f" DELETE FROM reports WHERE {q}; DELETE FROM citizens WHERE id='{citizen}';\"")
    print("(report images stay in the images dir, harmless)")


if __name__ == "__main__":
    main()
