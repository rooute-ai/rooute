"""Shared request helpers: settings, database sessions, templates, admin session."""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from .notes import note_lines

from .config import Settings
from .db import connect, get_setting
from .glyph import glyph_svg

APP_DIR = Path(__file__).resolve().parent
ADMIN_COOKIE = "rouute_admin"
ADMIN_SESSION_SECONDS = 8 * 3600

templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.filters["note_lines"] = note_lines
templates.env.globals["glyph"] = glyph_svg


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(settings: Annotated[Settings, Depends(get_settings)]) -> Iterator[sqlite3.Connection]:
    conn = connect(settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


DB = Annotated[sqlite3.Connection, Depends(get_db)]
Cfg = Annotated[Settings, Depends(get_settings)]


# ---------- Onboarding state ----------

def is_onboarded(conn: sqlite3.Connection) -> bool:
    return get_setting(conn, "onboarding_done") == "1"


def render(request: Request, name: str, status_code: int = 200, **ctx: object) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    conn = connect(settings.db_path)
    try:
        base = {
            "municipality": settings.municipality_name,
            "turnstile_site_key": settings.turnstile_site_key,
            "onboarded": is_onboarded(conn),
        }
    finally:
        conn.close()
    return templates.TemplateResponse(request, name, {**base, **ctx}, status_code=status_code)


# ---------- Admin session (signed expiry token, key stored in the database) ----------

def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def issue_admin_token(conn: sqlite3.Connection) -> str:
    secret = get_setting(conn, "secret_key") or ""
    expires = str(int(time.time()) + ADMIN_SESSION_SECONDS)
    return f"{expires}.{_sign(secret, 'admin:' + expires)}"


def is_admin(conn: sqlite3.Connection, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    expires, sig = token.split(".", 1)
    if not expires.isdigit() or int(expires) < time.time():
        return False
    secret = get_setting(conn, "secret_key") or ""
    return hmac.compare_digest(_sign(secret, "admin:" + expires), sig)
