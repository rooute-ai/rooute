"""Readable lines for the machine-written internal notes (JSON) on a problem's timeline."""

from __future__ import annotations

import json

SOURCES = {"d1": "Decision model", "d1-3b": "Decision model", "llm": "AI model", "gate": "Spam and quality check",
           "appeal": "Citizen appeal", "staff_review": "Staff review", "decision-model": "Decision model"}
REASONS = {"confident": "confident match", "private_property": "looks like private property",
           "other": "no department fits", "low_confidence": "not confident enough", "no_match": "no department fits"}


def _label(key: str) -> str:
    return key.replace("_", " ").capitalize()


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _value(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return _pct(v) if 0 <= v <= 1 else f"{v:.2f}"
    if isinstance(v, list):
        return ", ".join(_value(i) for i in v) or "none"
    return REASONS.get(v, str(v)) if isinstance(v, str) else str(v)


def note_lines(note: str | None) -> list[tuple[str, str]]:
    """[(label, text)] for a note. Plain text stays one line; JSON becomes a short list (top 3 for probabilities)."""
    if not note:
        return []
    try:
        data = json.loads(note)
    except ValueError:
        return [("", note)]
    if not isinstance(data, dict):
        return [("", note)]
    out: list[tuple[str, str]] = []
    if "source" in data:
        out.append(("Decided by", SOURCES.get(data["source"], str(data["source"]))))
    for key, v in data.items():
        if key == "source" or v in (None, "", [], {}):
            continue
        if isinstance(v, dict) and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v.values()):
            top = sorted(v.items(), key=lambda kv: -kv[1])[:3]
            out.append((_label(key), ", ".join(f"{k} {_pct(p)}" for k, p in top)))
        elif isinstance(v, dict):
            out.append((_label(key), ", ".join(f"{_label(k)} {_value(x)}" for k, x in v.items() if x not in (None, ""))))
        else:
            out.append((_label(key), _value(v)))
    return out
