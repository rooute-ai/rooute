"""Job loop. The phone holds one model at a time, so we drain one stage's queue before switching.

A model switch costs seconds, a call ~0.3 s. After MAX_STAGE_S on one stage we yield to any other stage that has
work, so a long queue cannot starve the rest. Stages that use the same phone model sit next to each other in STAGES
(describe, triage and route are all d1-3b) so rotating between them does not swap the model.
With the cloud provider (LLM_BASE_URL set) nothing swaps, so __main__ passes max_stage_s=0: rotate after every job.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable

from .common import GATE_KIND, Env, now
from .describe import stage_describe
from .embed import stage_embed
from .gate import stage_gate
from .route import stage_route
from .summarize import stage_summarize

log = logging.getLogger("rooute.worker")

LOCK_S = 600  # a claimed job not finished by then is treated as crashed and requeued

# ai_jobs.kind -> stage. Order matters: the three d1-3b stages are adjacent.
STAGES: dict[str, Callable] = {
    "describe": stage_describe,
    GATE_KIND: stage_gate,
    "route": stage_route,
    "summarize": stage_summarize,
    "embed": stage_embed,
}


def next_job(conn: sqlite3.Connection, kind: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM ai_jobs WHERE kind = ? AND status = 'queued' AND (run_after IS NULL OR run_after <= ?) "
        "ORDER BY priority DESC, created_at LIMIT 1", (kind, now())).fetchone()


def requeue_stale(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE ai_jobs SET status = 'queued', locked_until = NULL "
                 "WHERE status = 'running' AND locked_until < ?", (now(),))
    conn.commit()


def pick_order(kinds: list[str], cur: int, elapsed_s: float, max_stage_s: float) -> list[str]:
    """Stages to try, in order: stay on the current one, unless it has had its time cap, then it goes last."""
    order = kinds[cur:] + kinds[:cur]
    return order[1:] + order[:1] if elapsed_s > max_stage_s else order


class Scheduler:
    def __init__(self, conn: sqlite3.Connection, env: Env, max_stage_s: float = 120,
                 clock: Callable[[], float] = time.monotonic):
        self.conn, self.env, self.max_stage_s, self.clock = conn, env, max_stage_s, clock
        self.kinds = list(STAGES)
        self.cur, self.since = 0, clock()

    def step(self) -> str | None:
        """Run at most one job; return the kind that ran, or None when every queue is empty."""
        requeue_stale(self.conn)
        elapsed = self.clock() - self.since
        for kind in pick_order(self.kinds, self.cur, elapsed, self.max_stage_s):
            job = next_job(self.conn, kind)
            if job:
                break
        else:
            return None
        if kind != self.kinds[self.cur]:
            self.cur, self.since = self.kinds.index(kind), self.clock()
        elif elapsed > self.max_stage_s:
            self.since = self.clock()  # nobody else waiting: keep going, restart the clock
        self.run(kind, job)
        return kind

    def run(self, kind: str, job: sqlite3.Row) -> None:
        conn = self.conn
        conn.execute("UPDATE ai_jobs SET status = 'running', attempts = attempts + 1, locked_until = ? WHERE id = ?",
                     (now(LOCK_S), job["id"]))
        conn.commit()
        job = conn.execute("SELECT * FROM ai_jobs WHERE id = ?", (job["id"],)).fetchone()
        try:
            STAGES[kind](conn, job, self.env)
            conn.execute("UPDATE ai_jobs SET status = 'done', locked_until = NULL, finished_at = ? WHERE id = ?",
                         (now(), job["id"]))
        except Exception as exc:  # a stage failure must never kill the loop
            conn.rollback()
            log.warning("job %s (%s) failed: %s", job["id"], kind, exc)
            final = job["attempts"] >= self.env.max_attempts
            conn.execute("UPDATE ai_jobs SET status = ?, error = ?, locked_until = NULL, run_after = ?, "
                         "finished_at = ? WHERE id = ?",
                         ("failed" if final else "queued", str(exc)[:500], now(30 * job["attempts"]),
                          now() if final else None, job["id"]))
        conn.commit()
