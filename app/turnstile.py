"""Cloudflare Turnstile server-side verification."""

from __future__ import annotations

import logging

import httpx

from .config import Settings

log = logging.getLogger("rooute.turnstile")
VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def verify_turnstile(settings: Settings, token: str, remote_ip: str | None) -> bool:
    if not settings.turnstile_secret_key:
        # Development only: bootstrap already logs a warning about this.
        return True
    if not token:
        return False
    data = {"secret": settings.turnstile_secret_key, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    try:
        resp = httpx.post(VERIFY_URL, data=data, timeout=10)
        return bool(resp.json().get("success"))
    except (httpx.HTTPError, ValueError):
        log.exception("Turnstile verification failed")
        return False
