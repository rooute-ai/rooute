# Rouute

A problem tracker for municipalities: citizens report a problem in seconds, and the system works out who is responsible and makes sure it reaches them.

> Status: project description only. Nothing is implemented yet.

## Vision

Many big cities already have a problem-reporting app. The core promise is the same everywhere: a citizen sees a broken street light, takes a picture, and can reasonably trust it will be fixed. The citizen does not know, and should not need to know, which organisation is responsible.

Rouute's focus is what happens after the report: **routing, triage, aggregation and transparency**. Goal: **high signal, low noise**.

## Reporting (citizen side)

A report consists of:

- **Image** (required)
- **Location** (required; a report without a location is useless)
- **Notes** (optional)

Location is verified: it must be reasonably within the boundaries of the municipality and have reasonable accuracy.

## Triage, aggregation and categorisation

Many people will report many things of varying relevance, so the system must:

- **Categorise** each problem.
- **Aggregate** duplicates and near-duplicates into one problem. One broken street light is lower priority than ten people reporting the same clogged toilet.
- **Summarise and describe** the aggregated problem.
- **Estimate impact**: how big is this really? (A small pavement scratch might be 1 out of 100.)
- **Prioritise** within the queue of the department that will solve it.

## Routing

Problems can belong to different owners: a municipal department, a state-level institution, a company, or private property.

- **Private property:** the system must at least detect and flag it. What to do with such reports is **undecided**. The default leaning is to discard them rather than bother private owners.
- **Assign to a department, never to a specific person.** Ownership means a department/contact that takes responsibility.
- **Onboarding:** someone who knows the organisation's structure tells the system where tickets of each kind should go.

### A problem is its own entity and travels

The first routing attempt will often be wrong. A problem moves between departments:

1. A department receives it and says "out of scope".
2. The system asks that department: "where should we try next?"
3. If they don't know, the ticket goes to an **unsorted pile**, where an AI agent researches it or a human triages it.

### Routing pipeline (escalating)

1. **System 1 routing**: a fast, cheap model makes a first-pass decision. (Exact model choice to be researched.)
2. **Research agent**: if System 1 is not confident, an agent searches prior knowledge (past routing decisions, embeddings/RAG over the files) for similar cases.
3. **Human router**: if still not confident, it escalates to a human.

### Proprietary knowledge base

Every routing outcome feeds a wiki-like knowledge base: a **problem-type to owner map**. This is the system's long-term proprietary asset, built up by an agentic system over time.

## Transparency for citizens

Reporters can follow the journey of their problem, which builds trust:

- Where it was assigned, and when it was reassigned (to departments, not persons).
- Per-step **public comments** a citizen can read, plus **internal notes** that stay internal.
- Rerouting must never look embarrassing; the trace is worded accordingly (e.g. "our department doesn't handle this, so we are rerouting it").

### Two public statuses

1. **Looking for an owner**: the ticket has not yet reached the department that can solve it.
2. **With the responsible department**: it has reached the right department and will be solved as soon as possible.

Once with its department, the citizen also sees prioritisation context, e.g. "20 other people reported this; it is number 7 on the department's priority list".

## MVP scope (2-hour hackathon)

Bare-bones MVP: **mega simple everything, but very strong on visuals**. It has to feel great to use.

### Components

- **QR code** that opens a **progressive web app (PWA)** where a citizen enters a problem (image, location, optional notes).
- **Citizen identity**: no sign-in, no email (too much complexity for now).
  - A **CAPTCHA** on submission for basic spam protection.
  - On first use the app generates a **unique ID** and keeps it in persistent browser storage / cookies, so the person can come back and see their reports.
  - Each report gets a **unique link** (bookmarkable) showing the problem and its progress. Anyone with the link sees the journey.
  - IP address is not usable as identity (mobile connections change IP). Phone fingerprinting was floated for spam resistance but is not decided.
- **AI triage** using the System 1 model (see Routing pipeline) to categorise, aggregate and route.
- **Data model** for reports, aggregated problems, departments/owners, routing history and the problem-to-owner knowledge base (to be designed).
- **Admin interface** for onboarding departments and for the human router.

### Deployment: almost out-of-the-box

A municipality should be able to adopt this by downloading the repo and running one command.

- **Dockerised**, deployed with Docker (compose), with an out-of-the-box **Cloudflare tunnel** for public access, so no networking setup is needed.
- On first start it prints/shows:
  1. the **data-entry QR code** for citizens,
  2. the **admin link**,
  3. the **admin password**.
- All data lives in a **Docker named volume**.

### Not in the MVP

- Email notifications (planned for later, together with a proper sign-in).
- Real accounts / email verification.

## Open questions

- What to do with reports on private property (discard, notify, or something else).
- Which model to use for System 1 routing.
- Onboarding flow for capturing the organisational structure (who to ask, how to model departments across municipal, state and private levels).
- Tech stack (not chosen yet).
- Database choice (must work out of the box inside the Docker volume).
- Whether to fingerprint devices for spam resistance beyond CAPTCHA.

## Running it

### With Docker (what a municipality does)

```sh
cp .env.example .env      # set PUBLIC_BASE_URL, MUNICIPALITY_NAME, Turnstile + tunnel keys
docker compose up -d
docker compose logs rooute   # prints the QR link, admin link and the generated admin password
```

### Locally (development)

```sh
uv sync
ROUUTE_DATA_DIR=./data uv run uvicorn app.main:app --reload
uv run pytest
```

On first start Rouute creates its SQLite database, a signing secret and the citizen QR code
(`data/qr.png`). If `ADMIN_PASSWORD` is empty, a password is generated and printed once.

## AI worker

`python -m app.worker` (compose service `worker`, same image) drains the `ai_jobs` table through the phone models behind an OpenAI-style proxy (`MARTINPU_URL`, `MARTINPU_KEY`, see `.env.example`). Stages, as job kinds: `describe` (photo to typed fields, d1-3b) -> `triage` (spam gate: ok, suspect, spam; spam is closed as `not_found`, hidden, never deleted) -> `summarize` (fixed JSON template, lfm3-1.7b) -> `embed` (embeddinggemma-300m, nearest category, pain) -> `route` (department chosen by d1-3b from the `departments` table; confident means p1 >= 0.85, margin >= 0.30, not `other`, not private property; otherwise `escalated`). Model output is always JSON validated in code, retried, then a fallback is used. The loop drains one phone model's queue before switching, with a `MAX_STAGE_S` cap. Tests mock the phone: `uv run pytest tests/test_worker.py`.
