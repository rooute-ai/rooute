"""Staff dashboard: the ranked problem queue, the ticket page, event and plan forms.

All rules live in repo.py. These handlers only parse forms, check the admin session,
and render the result or the validation errors.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import RedirectResponse, Response

from . import repo
from .db import transaction
from .deps import ADMIN_COOKIE, DB, is_admin, render

router = APIRouter(prefix="/admin", include_in_schema=False)
Token = Annotated[str | None, Cookie(alias=ADMIN_COOKIE)]
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
FILTERS = ("all", "looking_for_owner", "with_department")


def _login_page(request: Request) -> Response:
    return render(request, "admin_login.html", page="admin", error=None)


def queue_page(request: Request, conn: sqlite3.Connection, token: str | None,
               status: str, dept: str, unsorted: bool) -> Response:
    if not is_admin(conn, token):
        return _login_page(request)
    status = status if status in FILTERS else "all"
    dept = dept if UUID_RE.fullmatch(dept or "") else ""
    rows = repo.queue_rows(conn, status=status, department_id=dept or None, unsorted=unsorted)
    departments = conn.execute("SELECT id, name FROM departments ORDER BY name").fetchall()
    return render(request, "admin_queue.html", page="admin", rows=rows, counts=repo.queue_counts(conn),
                  status=status, dept=dept, unsorted=unsorted, departments=departments)


def _ticket_page(request: Request, conn: sqlite3.Connection, group_id: str,
                 errors: list[str] | None = None, status_code: int = 200, form: dict | None = None) -> Response:
    data = repo.ticket(conn, group_id)
    if data is None:
        return Response("Not found", status_code=404)
    departments = conn.execute("SELECT id, name, contact_email, contact_phone FROM departments ORDER BY name").fetchall()
    return render(request, "admin_ticket.html", status_code=status_code, page="admin",
                  t=data, departments=departments, errors=errors or [], form=form or {},
                  resolutions=repo.RESOLUTIONS, plan_actions=repo.EVENT_ACTIONS)


@router.get("/tickets/{group_id}")
def ticket_view(group_id: str, request: Request, conn: DB, rouute_admin: Token = None) -> Response:
    if not is_admin(conn, rouute_admin):
        return _login_page(request)
    if not UUID_RE.fullmatch(group_id):
        return Response("Not found", status_code=404)
    return _ticket_page(request, conn, group_id)


@router.post("/tickets/{group_id}/events")
def ticket_event(group_id: str, request: Request, conn: DB, rouute_admin: Token = None,
                 action: Annotated[str, Form()] = "",
                 department_id: Annotated[str, Form()] = "",
                 public_note: Annotated[str, Form()] = "",
                 internal_note: Annotated[str, Form()] = "",
                 resolution: Annotated[str, Form()] = "",
                 suggested_next_text: Annotated[str, Form()] = "") -> Response:
    if not is_admin(conn, rouute_admin):
        return _login_page(request)
    if not UUID_RE.fullmatch(group_id):
        return Response("Not found", status_code=404)
    public_note = public_note.strip()[:1000]
    internal_note = internal_note.strip()[:1000]
    suggested_next_text = suggested_next_text.strip()[:500]
    form = {"action": action, "department_id": department_id, "public_note": public_note,
            "internal_note": internal_note, "resolution": resolution,
            "suggested_next_text": suggested_next_text}
    with transaction(request.app.state.settings.db_path) as tx:
        errors = repo.record_event(tx, group_id, action, department_id=department_id or None,
                                   public_note=public_note, internal_note=internal_note,
                                   resolution=resolution or None, suggested_next_text=suggested_next_text)
    if errors:
        with transaction(request.app.state.settings.db_path) as tx:
            return _ticket_page(request, tx, group_id, errors=errors, status_code=400, form=form)
    return RedirectResponse(f"/admin/tickets/{group_id}", status_code=303)


@router.post("/tickets/{group_id}/plan")
def ticket_plan(group_id: str, request: Request, conn: DB, rouute_admin: Token = None,
                status_description: Annotated[str, Form()] = "",
                plan: Annotated[str, Form()] = "",
                plan_due_at: Annotated[str, Form()] = "") -> Response:
    if not is_admin(conn, rouute_admin):
        return _login_page(request)
    if not UUID_RE.fullmatch(group_id):
        return Response("Not found", status_code=404)
    status_description = status_description.strip()[:500]
    plan = plan.strip()[:1000]
    plan_due_at = plan_due_at.strip()
    with transaction(request.app.state.settings.db_path) as tx:
        errors = repo.update_plan(tx, group_id, status_description, plan, plan_due_at)
    if errors:
        with transaction(request.app.state.settings.db_path) as tx:
            return _ticket_page(request, tx, group_id, errors=errors, status_code=400)
    return RedirectResponse(f"/admin/tickets/{group_id}", status_code=303)
