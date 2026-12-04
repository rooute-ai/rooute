"""Entry point: python -m app.worker"""

from __future__ import annotations

import logging
import os
import time

from ..config import load_settings
from ..db import connect, init_db
from .common import Env
from .embed import embed_categories
from .phone import CloudPhone, provider_from_env
from .scheduler import Scheduler

log = logging.getLogger("rooute.worker")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    settings = load_settings()
    init_db(settings.db_path)  # idempotent; the web app may not have started yet
    phone = provider_from_env()
    env = Env(phone=phone, images_dir=settings.images_dir,
              max_attempts=int(os.environ.get("MAX_ATTEMPTS", "5")),
              spam_gate=os.environ.get("SPAM_GATE", "on").strip().lower() != "off")
    conn = connect(settings.db_path)
    while True:
        try:
            embed_categories(conn, env)
            break
        except Exception as exc:  # phone down or categories not seeded yet: keep trying
            log.warning("category embedding failed, retrying: %s", exc)
            time.sleep(10)
    sched = Scheduler(conn, env, max_stage_s=0 if isinstance(phone, CloudPhone) else float(os.environ.get("MAX_STAGE_S", "120")))
    # cloud: nothing to swap (only embeddings use the phone), so rotate through the stages after every job
    while True:
        if sched.step() is None:
            time.sleep(2)


if __name__ == "__main__":
    main()
