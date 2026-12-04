"""Stage describe (ai_jobs.kind 'describe'): photo -> typed fields on d1-3b, so every later step is text-only."""

from __future__ import annotations

import base64
import io
import json
import sqlite3
from pathlib import Path

from PIL import Image

from .common import Env, enqueue, GATE_KIND, last_attempt
from .phone import PhoneError

EXTRA_KINDS = {"person_selfie": "portrait or selfie of a person",
               "meme_or_screenshot": "meme, text image or phone screenshot",
               "other": "anything else"}
SEVERITY = ["Cosmetic", "Annoying", "Needs fixing soon", "Dangerous now"]


def photo_data_url(path: Path, side: int = 640) -> str:
    """Downscale: full phone photos overflow the 4096-token context of the phone model."""
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((side, side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def kind_criteria(conn: sqlite3.Connection) -> dict[str, str]:
    """One option per category domain (listing a few of its categories), plus the spam-ish kinds."""
    rows = conn.execute("SELECT domain, group_concat(name, ', ') AS names FROM categories GROUP BY domain").fetchall()
    return {**{r["domain"]: r["names"][:120] for r in rows}, **EXTRA_KINDS}


def _unit(x, what: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0.0 <= x <= 1.0:
        raise PhoneError(f"invalid {what}: {x!r}")
    return float(x)


def parse_answers(answers: dict, kinds: dict[str, str]) -> dict:
    """Validate the d1-3b answers in code; raise PhoneError on any deviation."""
    try:
        kind = answers["kind"]
        probs = kind["probabilities"]
        top = kind["choice"]
        if top not in kinds:
            raise PhoneError(f"unknown kind {top!r}")
        kind_p = max(_unit(p, "probability") for p in probs.values())
        real = _unit(answers["real_problem"]["noul"], "real_problem")
        sev = answers["severity"]
        legend, sprobs = sev["legend"], sev["probabilities"]
        label = legend[max(sprobs, key=lambda k: _unit(sprobs[k], "severity probability"))]
        if label not in SEVERITY:
            raise PhoneError(f"unknown severity {label!r}")
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise PhoneError(f"bad vision answers: {type(exc).__name__}") from exc
    return {"kind": top, "kind_p": round(kind_p, 3), "real_problem": round(real, 3), "severity": label}


def describe_photo(conn: sqlite3.Connection, env: Env, image_path: str) -> dict:
    kinds = kind_criteria(conn)
    answers = env.phone.systemone(
        "Citizen report photo.",
        {"kind": {"type": "choice", "instructions": "What does the photo show?", "criteria": kinds},
         "real_problem": {"type": "noul", "instructions": "Does the photo show a real physical municipal problem "
                          "rather than a selfie, meme, screenshot or unrelated image?"},
         "severity": {"type": "score", "instructions": "How severe is the problem shown?", "criteria": SEVERITY}},
        images=[photo_data_url(env.images_dir / image_path, getattr(env.phone, "image_side", 640))],
    )
    return parse_answers(answers, kinds)


def stage_describe(conn: sqlite3.Connection, job: sqlite3.Row, env: Env) -> None:
    rep = conn.execute("SELECT id, image_path FROM reports WHERE id = ?", (job["report_id"],)).fetchone()
    if not rep["image_path"]:  # a report without a photo goes straight to the gate on its notes
        enqueue(conn, job, GATE_KIND)
        return
    try:
        vision = describe_photo(conn, env, rep["image_path"])
        conn.execute("UPDATE reports SET ai_vision = ? WHERE id = ?", (json.dumps(vision), rep["id"]))
    except (PhoneError, OSError) as exc:
        if not last_attempt(env, job):
            raise  # retry the model first
        print("vision failed, continuing without it:", exc, flush=True)  # notes-only reports still flow
    enqueue(conn, job, GATE_KIND)
