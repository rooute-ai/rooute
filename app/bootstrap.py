"""First-start setup: schema, seed categories, admin password, signing secret, citizen QR code."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from pathlib import Path

import qrcode

from .config import Settings
from .db import get_setting, init_db, set_setting, transaction
from .seed import load_categories

log = logging.getLogger("rooute.bootstrap")

PBKDF2_ITERATIONS = 600_000


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
    return hmac.compare_digest(digest.hex(), digest_hex)


def write_qr(url: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    qrcode.make(url, box_size=12, border=3).save(path)


def bootstrap(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    generated_password: str | None = None
    with transaction(settings.db_path) as conn:
        load_categories(conn, settings.seed_dir)
        if get_setting(conn, "secret_key") is None:
            set_setting(conn, "secret_key", secrets.token_hex(32))
        if get_setting(conn, "admin_password_hash") is None:
            if settings.admin_password:
                password = settings.admin_password
            else:
                password = secrets.token_urlsafe(12)
                generated_password = password
            set_setting(conn, "admin_password_hash", hash_password(password))

    write_qr(f"{settings.public_base_url}/report", settings.data_dir / "qr.png")

    print("\n" + "=" * 60, flush=True)
    print(" Rouute is ready", flush=True)
    print(f"   Citizen QR code : {settings.public_base_url}/report", flush=True)
    print(f"                     (image: {settings.data_dir / 'qr.png'})", flush=True)
    print(f"   Admin link      : {settings.public_base_url}/admin", flush=True)
    if generated_password:
        print(f"   Admin password  : {generated_password}", flush=True)
        print("   (generated once; set ADMIN_PASSWORD to choose your own)", flush=True)
    print("=" * 60 + "\n", flush=True)
    if not settings.turnstile_secret_key:
        log.warning("TURNSTILE_SECRET_KEY is empty: CAPTCHA verification is disabled (dev only)")
