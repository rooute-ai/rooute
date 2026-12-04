"""Admin onboarding: departments, problem catalogue, review.

Routing is not a hand-made table. Per docs/database.md, the AI routes problems, and it
reads each department's description to decide where a problem goes. So onboarding asks
departments to describe what they handle, and it shows the problem catalogue that
citizens can report from. Owner assignment is learned by the system, not configured here.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import RedirectResponse, Response

from .db import set_setting, transaction
from .deps import ADMIN_COOKIE, DB, is_admin, is_onboarded, render

router = APIRouter(prefix="/admin/setup", include_in_schema=False)
Token = Annotated[str | None, Cookie(alias=ADMIN_COOKIE)]
MIN_DESCRIPTION = 20


def _guard(conn: sqlite3.Connection, token: str | None) -> Response | None:
    return None if is_admin(conn, token) else RedirectResponse("/admin", status_code=303)


def _clean(value: str, limit: int) -> str:
    return value.strip()[:limit]


def _steps(conn: sqlite3.Connection, current: str) -> list[dict]:
    departments = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0]
    catalogue = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    steps = [
        {"key": "departments", "n": "01", "title": "Departments", "href": "/admin/setup/departments",
         "done": departments > 0},
        {"key": "catalogue", "n": "02", "title": "Problem types", "href": "/admin/setup/catalogue",
         "done": catalogue > 0},
        {"key": "review", "n": "03", "title": "Review", "href": "/admin/setup/review",
         "done": is_onboarded(conn)},
    ]
    for step in steps:
        step["current"] = step["key"] == current
    return steps


# ---------- Overview ----------

@router.get("")
def overview(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    steps = _steps(conn, current="")
    return render(request, "setup_overview.html", page="admin", steps=steps,
                  onboarded=is_onboarded(conn), done_count=sum(s["done"] for s in steps))


# ---------- 01 Departments ----------

def _departments_page(request: Request, conn: sqlite3.Connection, errors: list[str],
                      values: dict[str, str], status_code: int = 200) -> Response:
    departments = conn.execute("SELECT * FROM departments ORDER BY name").fetchall()
    return render(request, "setup_departments.html", status_code=status_code, page="admin",
                  steps=_steps(conn, "departments"), departments=departments, errors=errors, values=values,
                  min_description=MIN_DESCRIPTION)


@router.get("/departments")
def departments_form(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    return _departments_page(request, conn, [], {"name": "", "contact_email": "", "contact_phone": "",
                                                 "description": ""})


@router.post("/departments")
def departments_add(request: Request, conn: DB, rouute_admin: Token = None,
                    name: Annotated[str, Form()] = "",
                    contact_email: Annotated[str, Form()] = "",
                    contact_phone: Annotated[str, Form()] = "",
                    description: Annotated[str, Form()] = "") -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    name = _clean(name, 80)
    contact_email = _clean(contact_email, 200)
    contact_phone = _clean(contact_phone, 40)
    description = _clean(description, 1000)
    values = {"name": name, "contact_email": contact_email, "contact_phone": contact_phone,
              "description": description}
    errors: list[str] = []
    if not name:
        errors.append("Give the department a name.")
    if not contact_email and not contact_phone:
        errors.append("Add a shared inbox or a shared phone line, so reports can reach the team.")
    if len(description) < MIN_DESCRIPTION:
        errors.append(f"Describe what the department handles in at least {MIN_DESCRIPTION} characters. "
                      "Rouute uses this description to route problems.")
    if errors:
        return _departments_page(request, conn, errors, values, status_code=400)
    with transaction(request.app.state.settings.db_path) as tx:
        tx.execute("INSERT INTO departments (id, name, contact_email, contact_phone, description) "
                   "VALUES (?, ?, ?, ?, ?)",
                   (str(uuid.uuid4()), name, contact_email or None, contact_phone or None, description))
    return RedirectResponse("/admin/setup/departments", status_code=303)


@router.post("/departments/{dept_id}/delete")
def departments_delete(dept_id: str, request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    in_use = conn.execute(
        "SELECT (SELECT COUNT(*) FROM problem_events WHERE department_id = ?) + "
        "(SELECT COUNT(*) FROM users WHERE department_id = ?)", (dept_id, dept_id)
    ).fetchone()[0]
    if not in_use:
        with transaction(request.app.state.settings.db_path) as tx:
            tx.execute("DELETE FROM departments WHERE id = ?", (dept_id,))
    return RedirectResponse("/admin/setup/departments", status_code=303)


# ---------- 02 Problem catalogue (read-only; from seed/categories.csv) ----------

@router.get("/catalogue")
def catalogue(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    rows = conn.execute(
        "SELECT domain, name, source, default_pain, default_effort, default_cost, group_radius_m "
        "FROM categories ORDER BY domain, name"
    ).fetchall()
    domains: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        domains.setdefault(row["domain"], []).append(row)
    return render(request, "setup_catalogue.html", page="admin", steps=_steps(conn, "catalogue"),
                  domains=domains, total=len(rows))


# ---------- 03 Review ----------

@router.get("/review")
def review(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    departments = conn.execute("SELECT * FROM departments ORDER BY name").fetchall()
    blockers: list[str] = []
    if not departments:
        blockers.append("Add at least one department (step 02).")
    catalogue_count = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    if catalogue_count == 0:
        blockers.append("The problem catalogue is empty. Restart the app so it loads the seed file.")
    return render(request, "setup_review.html", page="admin", steps=_steps(conn, "review"),
                  departments=departments, blockers=blockers,
                  municipality=request.app.state.settings.municipality_name,
                  catalogue_count=catalogue_count)


@router.post("/finish")
def finish(request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if (guard := _guard(conn, rouute_admin)) is not None:
        return guard
    has_departments = conn.execute("SELECT COUNT(*) FROM departments").fetchone()[0] > 0
    if not has_departments:
        return RedirectResponse("/admin/setup/review", status_code=303)
    with transaction(request.app.state.settings.db_path) as tx:
        set_setting(tx, "onboarding_done", "1")
    return RedirectResponse("/admin", status_code=303)
