"""Rouute web app: citizen PWA, tracker pages, admin login and onboarding."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Cookie, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .bootstrap import bootstrap, verify_password
from .config import Settings, load_settings
from .db import get_setting
from . import repo
from .deps import (
    ADMIN_COOKIE,
    APP_DIR,
    DB,
    Cfg,
    issue_admin_token,
    is_admin,
    is_onboarded,
    render,
)
from .embedding_map import router as embedding_map_router
from .images import InvalidImage, save_report_image
from .onboarding import router as onboarding_router
from .dashboard import queue_page, router as dashboard_router
from .turnstile import verify_turnstile

CITIZEN_COOKIE = "rouute_citizen"
ADMIN_SESSION_SECONDS = 8 * 3600
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
MEDIA_RE = re.compile(r"^[a-f0-9]{32}\.jpg$")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    bootstrap(settings)
    app.state.settings = settings
    yield


app = FastAPI(title="Rouute", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(onboarding_router)
app.include_router(dashboard_router)
app.include_router(embedding_map_router)

Token = Annotated[str | None, Cookie(alias=ADMIN_COOKIE)]
Citizen = Annotated[str | None, Cookie(alias=CITIZEN_COOKIE)]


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
    rouute_citizen: Citizen = None,
) -> Response:
    values = {"lat": lat, "lng": lng, "accuracy": accuracy, "notes": notes}
    errors: list[str] = []

    client_ip = request.client.host if request.client else None
    if not verify_turnstile(cfg, cf_turnstile_response, client_ip):
        errors.append("The security check failed. Please try again.")

    notes = notes.strip()[:1000]
    raw = b""
    if photo is not None and photo.filename:
        raw = await photo.read(cfg.max_upload_bytes + 1)
        if len(raw) > cfg.max_upload_bytes:
            errors.append("The photo is too large (15 MB max).")

    lat_f = lng_f = float("nan")
    try:
        lat_f, lng_f = float(lat), float(lng)
        if not (-90 <= lat_f <= 90 and -180 <= lng_f <= 180):
            raise ValueError
    except ValueError:
        errors.append("We need the location of the problem. Please allow location and try again.")

    accuracy_f: float | None = None
    if accuracy:
        try:
            accuracy_f = float(accuracy)
        except ValueError:
            accuracy_f = None
    if accuracy_f is not None and accuracy_f > cfg.max_location_accuracy_m:
        errors.append("Your location is too imprecise. Move somewhere open and try again.")

    if not raw and not notes:
        errors.append("Please add a photo or describe the problem in words.")

    image_name = ""  # '' = no photo; every page and stage treats it as absent
    if not errors and raw:
        try:
            image_name = save_report_image(raw, cfg.images_dir)
        except InvalidImage as exc:
            errors.append(str(exc))

    if errors:
        return render(request, "report.html", status_code=400, page="report",
                      errors=errors, values=values)

    citizen_id = repo.ensure_citizen(conn, rouute_citizen if rouute_citizen and UUID_RE.fullmatch(rouute_citizen) else None)
    report_id = repo.create_report(conn, citizen_id, image_name, lat_f, lng_f, accuracy_f, notes)
    conn.commit()
    response = RedirectResponse(f"/r/{report_id}", status_code=303)
    response.set_cookie(CITIZEN_COOKIE, citizen_id, max_age=5 * 365 * 24 * 3600,
                        httponly=True, samesite="lax", secure=cfg.public_base_url.startswith("https://"))
    return response


@app.get("/r/{report_id}.json", include_in_schema=False)
def tracker_json(request: Request, report_id: str, conn: DB) -> Response:
    """Live data for the tracker page. Same capability as the page: knowing the id is enough."""
    if not UUID_RE.fullmatch(report_id):
        raise HTTPException(404)
    view = repo.tracker_view(conn, report_id)
    if view is None:
        raise HTTPException(404)
    body = repo.tracker_json(view)
    etag = f'"{body["version"]}"'
    headers = {"Cache-Control": "no-store", "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(json.dumps(body), media_type="application/json", headers=headers)


@app.get("/r/{report_id}", response_class=HTMLResponse)
def tracker(request: Request, report_id: str, conn: DB) -> Response:
    if not UUID_RE.fullmatch(report_id):
        raise HTTPException(404)
    view = repo.tracker_view(conn, report_id)
    if view is None:
        raise HTTPException(404)
    return render(request, "tracker.html", page="tracker", view=view,
                  version=repo.tracker_json(view)["version"], public_url=f"/r/{report_id}")


@app.post("/r/{report_id}/appeal", include_in_schema=False)
def appeal(report_id: str, conn: DB, reason: Annotated[str, Form()] = "") -> Response:
    """Appeal a gate-closed report. Capability is the link, like the tracker page itself."""
    if not UUID_RE.fullmatch(report_id):
        raise HTTPException(404)
    err = repo.appeal(conn, report_id, reason.strip()[:500])
    if err == "not_found":
        raise HTTPException(404)
    if err:
        return Response(err, status_code=409, media_type="text/plain")
    conn.commit()
    return RedirectResponse(f"/r/{report_id}", status_code=303)


@app.get("/my", response_class=HTMLResponse)
def my_reports(request: Request, conn: DB, rouute_citizen: Citizen = None) -> HTMLResponse:
    """Each report with its current public status, and a version that changes whenever it does."""
    items = []
    if rouute_citizen and UUID_RE.fullmatch(rouute_citizen):
        for r in repo.citizen_reports(conn, rouute_citizen):
            view = repo.tracker_view(conn, r["id"])
            if view is None:
                continue
            items.append({"row": r, "view": view, "version": repo.tracker_json(view)["version"]})
    return render(request, "my.html", page="my", items=items)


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
def manifest(conn: DB, cfg: Cfg) -> Response:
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
    return FileResponse(APP_DIR / "static" / "js" / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


# ---------- Admin ----------

@app.get("/admin", response_class=HTMLResponse)
def admin_home(request: Request, conn: DB, rouute_admin: Token = None,
               status: str = "all", dept: str = "", unsorted: bool = False) -> Response:
    if not is_admin(conn, rouute_admin):
        return render(request, "admin_login.html", page="admin", error=None)
    if not is_onboarded(conn):
        return RedirectResponse("/admin/setup", status_code=303)
    return queue_page(request, conn, rouute_admin, status, dept, unsorted)


@app.get("/admin/reports", response_class=HTMLResponse)
def admin_reports(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if not is_admin(conn, rouute_admin):
        return render(request, "admin_login.html", page="admin", error=None)
    return render(request, "admin_reports.html", page="admin", reports=repo.admin_reports(conn))


@app.post("/admin/login", response_class=HTMLResponse)
def admin_login(request: Request, cfg: Cfg, conn: DB, password: Annotated[str, Form()] = "") -> Response:
    stored = get_setting(conn, "admin_password_hash") or ""
    if not stored or not verify_password(password, stored):
        return render(request, "admin_login.html", status_code=401, page="admin", error="Wrong password.")
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(ADMIN_COOKIE, issue_admin_token(conn), max_age=ADMIN_SESSION_SECONDS,
                        httponly=True, samesite="strict", secure=cfg.public_base_url.startswith("https://"))
    return response


@app.post("/admin/logout", include_in_schema=False)
def admin_logout() -> RedirectResponse:
    response = RedirectResponse("/admin", status_code=303)
    response.delete_cookie(ADMIN_COOKIE)
    return response
