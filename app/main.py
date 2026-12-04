"""Rouute web app: citizen PWA, tracker pages, minimal admin login."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Cookie, Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .bootstrap import bootstrap, verify_password
from .config import Settings, load_settings
from .db import connect, get_setting
from .glyph import glyph_svg
from .images import InvalidImage, save_report_image
from .turnstile import verify_turnstile

APP_DIR = Path(__file__).resolve().parent
CITIZEN_COOKIE = "rouute_citizen"
ADMIN_COOKIE = "rouute_admin"
ADMIN_SESSION_SECONDS = 8 * 3600
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
MEDIA_RE = re.compile(r"^[a-f0-9]{32}\.jpg$")

PUBLIC_STATUS = {
    "looking_for_owner": "Looking for an owner",
    "with_department": "With the responsible department",
    "solved": "Solved",
}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    bootstrap(settings)
    app.state.settings = settings
    yield


app = FastAPI(title="Rouute", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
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


def render(request: Request, name: str, status_code: int = 200, **ctx: object) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    base = {
        "municipality": settings.municipality_name,
        "turnstile_site_key": settings.turnstile_site_key,
    }
    return templates.TemplateResponse(
        request, name, {**base, **ctx}, status_code=status_code
    )


def ensure_citizen(response: Response, citizen: str | None) -> str:
    if citizen and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", citizen):
        return citizen
    new_id = secrets.token_urlsafe(24)
    response.set_cookie(
        CITIZEN_COOKIE,
        new_id,
        max_age=5 * 365 * 24 * 3600,
        httponly=True,
        samesite="lax",
        secure=True,
    )
    return new_id


# ---------- Citizen side ----------

@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    return RedirectResponse("/report", status_code=303)


@app.get("/report", response_class=HTMLResponse)
def report_form(request: Request) -> HTMLResponse:
    return render(request, "report.html", page="report", errors=[], values={})


@app.post("/report", response_class=HTMLResponse)
async def submit_report(
    request: Request,
    cfg: Cfg,
    conn: DB,
    photo: Annotated[UploadFile | None, Form()] = None,
    lat: Annotated[str, Form()] = "",
    lng: Annotated[str, Form()] = "",
    accuracy: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
    cf_turnstile_response: Annotated[str, Form(alias="cf-turnstile-response")] = "",
    rouute_citizen: Annotated[str | None, Cookie(alias=CITIZEN_COOKIE)] = None,
) -> Response:
    values = {"lat": lat, "lng": lng, "accuracy": accuracy, "notes": notes}
    errors: list[str] = []

    if not verify_turnstile(cfg, cf_turnstile_response, request.client.host if request.client else None):
        errors.append("The security check failed. Please try again.")

    raw = b""
    if photo is None or not photo.filename:
        errors.append("Please add a photo of the problem.")
    else:
        raw = await photo.read(cfg.max_upload_bytes + 1)
        if not raw:
            errors.append("Please add a photo of the problem.")
        elif len(raw) > cfg.max_upload_bytes:
            errors.append("The photo is too large (15 MB max).")

    try:
        lat_f, lng_f = float(lat), float(lng)
        if not (-90 <= lat_f <= 90 and -180 <= lng_f <= 180):
            raise ValueError
    except ValueError:
        lat_f = lng_f = float("nan")
        errors.append("We need the location of the problem. Please allow location and try again.")

    accuracy_f: float | None = None
    if accuracy:
        try:
            accuracy_f = float(accuracy)
        except ValueError:
            accuracy_f = None
    if accuracy_f is not None and accuracy_f > cfg.max_location_accuracy_m:
        errors.append("Your location is too imprecise. Move somewhere open and try again.")

    notes = notes.strip()[:1000]
    if len(notes) > 1000:
        errors.append("Notes are too long.")

    image_name = ""
    if not errors:
        try:
            image_name = save_report_image(raw, cfg.images_dir)
        except InvalidImage as exc:
            errors.append(str(exc))

    if errors:
        return render(request, "report.html", status_code=400, page="report",
                      errors=errors, values=values)

    slug = secrets.token_urlsafe(6)
    response = RedirectResponse(f"/r/{slug}", status_code=303)
    citizen_id = ensure_citizen(response, rouute_citizen)
    conn.execute(
        "INSERT INTO reports (id, citizen_id, image_file, lat, lng, accuracy_m, notes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (slug, citizen_id, image_name, lat_f, lng_f, accuracy_f, notes or None),
    )
    conn.commit()
    return response


def _load_report(conn: sqlite3.Connection, slug: str) -> sqlite3.Row:
    if not SLUG_RE.match(slug):
        raise HTTPException(404)
    row = conn.execute(
        "SELECT r.*, p.status AS problem_status FROM reports r "
        "LEFT JOIN problems p ON p.id = r.problem_id WHERE r.id = ?",
        (slug,),
    ).fetchone()
    if row is None:
        raise HTTPException(404)
    return row


def _public_status(row: sqlite3.Row) -> str:
    status = row["problem_status"] or "looking_for_owner"
    return PUBLIC_STATUS.get(status, PUBLIC_STATUS["looking_for_owner"])


@app.get("/r/{slug}", response_class=HTMLResponse)
def tracker(request: Request, slug: str, conn: DB) -> HTMLResponse:
    row = _load_report(conn, slug)
    return render(
        request, "tracker.html", page="tracker", report=row,
        status_label=_public_status(row), public_url=f"/r/{row['id']}",
    )


@app.get("/my", response_class=HTMLResponse)
def my_reports(request: Request, conn: DB,
               rouute_citizen: Annotated[str | None, Cookie(alias=CITIZEN_COOKIE)] = None) -> HTMLResponse:
    rows = []
    if rouute_citizen:
        rows = conn.execute(
            "SELECT id, created_at, notes, image_file, problem_id FROM reports "
            "WHERE citizen_id = ? ORDER BY created_at DESC", (rouute_citizen,)
        ).fetchall()
    return render(request, "my.html", page="my", reports=rows)


@app.get("/media/{name}")
def media(name: str, cfg: Cfg) -> FileResponse:
    if not MEDIA_RE.match(name):
        raise HTTPException(404)
    path = cfg.images_dir / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/qr.png", include_in_schema=False)
def qr(cfg: Cfg) -> FileResponse:
    path = cfg.data_dir / "qr.png"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest(cfg: Cfg) -> Response:
    import json
    body = {
        "name": f"Rouute · {cfg.municipality_name}",
        "short_name": "Rouute",
        "start_url": "/report",
        "scope": "/",
        "display": "standalone",
        "background_color": "#F2F1EE",
        "theme_color": "#0E0E0E",
        "icons": [
            {"src": "/static/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/img/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    }
    return Response(json.dumps(body), media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker() -> FileResponse:
    # Served from the root so its scope covers the whole app.
    return FileResponse(APP_DIR / "static" / "js" / "sw.js",
                        media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


# ---------- Admin (minimal: login + report list; full dashboard comes next) ----------

def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _issue_admin_token(conn: sqlite3.Connection) -> str:
    secret = get_setting(conn, "secret_key") or ""
    expires = str(int(time.time()) + ADMIN_SESSION_SECONDS)
    return f"{expires}.{_sign(secret, 'admin:' + expires)}"


def is_admin(conn: sqlite3.Connection, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    expires, sig = token.split(".", 1)
    secret = get_setting(conn, "secret_key") or ""
    if not expires.isdigit() or int(expires) < time.time():
        return False
    return hmac.compare_digest(_sign(secret, "admin:" + expires), sig)


def _cookie_secure(cfg: Settings) -> bool:
    return cfg.public_base_url.startswith("https://")


@app.get("/admin", response_class=HTMLResponse)
def admin_home(request: Request, conn: DB,
               rouute_admin: Annotated[str | None, Cookie(alias=ADMIN_COOKIE)] = None) -> HTMLResponse:
    if not is_admin(conn, rouute_admin):
        return render(request, "admin_login.html", page="admin", error=None)
    reports = conn.execute(
        "SELECT id, created_at, lat, lng, accuracy_m, notes, problem_id FROM reports "
        "ORDER BY created_at DESC LIMIT 200"
    ).fetchall()
    return render(request, "admin_reports.html", page="admin", reports=reports)


@app.post("/admin/login", response_class=HTMLResponse)
def admin_login(request: Request, cfg: Cfg, conn: DB,
                password: Annotated[str, Form()] = "") -> Response:
    stored = get_setting(conn, "admin_password_hash") or ""
    if not stored or not verify_password(password, stored):
        return render(request, "admin_login.html", status_code=401, page="admin",
                      error="Wrong password.")
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(ADMIN_COOKIE, _issue_admin_token(conn), max_age=ADMIN_SESSION_SECONDS,
                        httponly=True, samesite="strict", secure=_cookie_secure(cfg))
    return response


@app.post("/admin/logout", include_in_schema=False)
def admin_logout() -> RedirectResponse:
    response = RedirectResponse("/admin", status_code=303)
    response.delete_cookie(ADMIN_COOKIE)
    return response
