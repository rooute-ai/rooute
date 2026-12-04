# Rouute hackathon MVP: implementation guide

Note: Martin asked for this "based on jev documentation". No such doc was found (the only "jev" hits are unrelated game-bot code in NPU-gamebots). This guide is built from README.md, docs/database.md and the current code.

## What runs where (`docker-compose.yml`)

| Service | What it does |
|---|---|
| `app` | Flask + gunicorn on :8000 (`app/app.py`). SQLite at `/data/rouute.db`, photos in `/data/images/`. |
| `worker` | `app/worker.py`. Polls `ai_job`, does summary, embedding, category triage. Same image as `app`, shares volume `rouute-data`. |
| `ollama` | Serves `embeddinggemma-2` (worker pulls it on first start; wait for "model embeddinggemma-2 ready" in worker logs). |
| `tunnel` | Cloudflare quick tunnel to `http://app:8000`. No account needed. Public URL changes on every restart. |
| Phone NPU | Not in compose. Summary uses `lfm3-1.7b` on the phone via the MartiNPU proxy. |

Config lives in `.env` (gitignored, never commit, never paste it in chat): `MARTINPU_URL`, `MARTINPU_KEY`, `SUMMARY_MODEL`. If the phone is offline the summary fails and the worker falls back to raw notes for the embedding (summary stays NULL).

## Start

```
docker compose up -d --build
docker compose logs tunnel        # find https://<random>.trycloudflare.com
docker compose logs -f worker     # model pull + job progress
```

Note: `app` has no `ports:` mapping, so it is reachable only through the tunnel (or add `ports: ["8000:8000"]` for local dev). Data survives restarts in the named volumes `rouute-data` and `ollama-data`.

## Request flow for one report

1. `GET /` renders `templates/form.html`: photo, GPS location, notes. A citizen UUID is made in `localStorage` (`rouute_citizen`).
2. Form POSTs multipart to `POST /api/reports`. Validation: honeypot field `website`, UUID, image/*, lat/lng range, accuracy at most 200 m, image at most 10 MB.
3. In one transaction it inserts `citizen` (if new), a new `problem_group`, the `report`, a `problem_event` ("created", "Report received.") and an `ai_job` (kind `triage`, status `queued`). Returns `{id, url: "/r/<id>"}`.
4. `worker` picks the oldest queued job (`run()`): summary of notes via MartiNPU `/chat/completions`, embedding via Ollama `/api/embed`, cosine similarity against the 100 pre-embedded categories (`seed/categories.csv`), best match is written to `report` and `problem_group` (category, summary, embedding, `pain`). Failures retry up to 5 times with backoff.
5. `GET /r/<report_id>` shows photo, event timeline, report count in the group, category, and a "pending" state while the job is `queued`/`running`. Status is derived from the last event: "Looking for an owner" / "With the responsible department" / "Closed".

## Built vs mocked

Built:
- Report form, validation, photo storage, unique report link, citizen id in localStorage.
- Schema (`app/schema.sql`: citizen, category, department, user, problem_group, report, problem_event, comment, ai_job), seeded with 100 categories on first start.
- Job queue, summary, embeddings, nearest-category triage, report page with timeline.
- Docker compose with tunnel.

Mocked or missing:
- No CAPTCHA (only a honeypot). No PWA manifest or service worker.
- No duplicate aggregation: every report creates its own `problem_group`, and `merged_into_group_id` is only followed on read, never set. `docs/database.md` describes the intended merge, staleness and recurrence rules.
- No routing: nothing creates `department` rows or `accepted` events, so every report stays "Looking for an owner".
- Photo-only reports are not triaged (no vision step); the worker skips them.
- No map, dashboard, QR page, admin, or first-start printout of admin link/password.
- Impact is just the category's `default_pain`.

## Prioritised to-do for the demo (2 hours)

1. **Smoke test the full loop (15 min).** Start the stack, submit one report from a phone via the tunnel URL, confirm the report page shows a category after the job finishes. Check `docker compose logs worker` for phone/proxy errors. Do this first; everything else depends on it.
2. **`/qr` page (15 min).** Add a route in `app/app.py` that renders a big QR of the request's public URL (`request.host_url`, which is the tunnel host when behind cloudflared; you may need `ProxyFix`). Add `qrcode` or `segno` to `app/requirements.txt`, or use a client-side JS QR lib. Maximum visual payoff for little effort.
3. **Live dashboard with map (40 min).** `GET /dashboard` plus `GET /api/groups` returning `problem_group` joined with category, count, lat/lng (of `first_report_id`), pain. Render with Leaflet + OSM tiles via CDN, markers sized/coloured by pain and report count, poll every 3-5 s. Style it for the projector.
4. **Duplicate aggregation (20 min).** In `worker.run()`, before creating the group's own category, find an open group within the category's `group_radius_m` and with embedding cosine above a threshold; set the new group's `merged_into_group_id` and add a `problem_event`. This makes "20 other people reported this" real.
5. **Routing and admin (30 min).** `/admin` behind a password from env (generate and log it at startup): CRUD `department`, a category-to-department map, and a button that adds an `accepted` event so the citizen page flips to "With the responsible department". Hardcode a mapping from category domain to department if short on time.
6. **If time remains:** PWA manifest + service worker, a CAPTCHA, a vision step for photo-only reports, a seeded demo dataset so the dashboard is not empty.

## Gotchas

- Quick tunnel URLs change on restart; reprint the QR after `docker compose restart tunnel`.
- Single gunicorn worker with 8 threads and SQLite WAL: fine for a demo, do not add workers.
- Schema changes: `init_db()` uses `CREATE TABLE IF NOT EXISTS`, so edits to existing tables do not apply to an existing volume. Use `docker compose down -v` (wipes data) or add `ALTER TABLE`.
- The `app/templates/` and `seed/` files are copied at build time; rebuild with `docker compose up -d --build` after edits.
