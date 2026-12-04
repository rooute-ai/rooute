# Database design

Status: design agreed in a brainstorm on 2026-12-04. Nothing is implemented yet.

Target: SQLite inside the Docker named volume (with a vector extension such as sqlite-vec for embeddings). Images are files in the volume; rows store only their path.

## Diagram

```mermaid
erDiagram
    CITIZEN ||--o{ REPORT : submits
    REPORT ||--|| PROBLEM_GROUP : "starts its own"
    PROBLEM_GROUP |o--o{ PROBLEM_GROUP : "merged into (older wins)"
    PROBLEM_GROUP |o--o{ PROBLEM_GROUP : "recurrence of"
    PROBLEM_GROUP ||--o{ PROBLEM_EVENT : "workflow ledger"
    CATEGORY ||--o{ REPORT : "triaged as"
    CATEGORY ||--o{ PROBLEM_GROUP : "is a"
    DEPARTMENT ||--o{ USER : employs
    DEPARTMENT ||--o{ PROBLEM_EVENT : "assigned to"
    USER ||--o{ PROBLEM_EVENT : "acted"
    PROBLEM_GROUP ||--o{ COMMENT : "discussion"
    USER ||--o{ COMMENT : writes
    USER |o--o{ PROBLEM_GROUP : "updated plan"
    AI_JOB |o--o{ PROBLEM_EVENT : "result"
    REPORT ||--o{ AI_JOB : "summarize / triage"
    PROBLEM_GROUP ||--o{ AI_JOB : "match / describe / route"

    CITIZEN {
        uuid id PK
        timestamp created_at
    }
    REPORT {
        uuid id PK
        uuid citizen_id FK
        uuid problem_group_id FK "the group it started (fixed)"
        text image_path
        float lat
        float lng
        float accuracy_m
        text notes
        text ai_summary
        blob embedding
        text embedding_model
        int category_id FK "this report's triage"
        float category_distance
        int pain "1-10, what THIS person suffers"
        text intake "new_group | joined | joined_silently | stale | reopened | recurrence"
        timestamp created_at
    }
    PROBLEM_GROUP {
        uuid id PK
        uuid first_report_id FK "location anchor for the radius"
        int category_id FK
        text title "AI, kept up to date"
        text summary "AI, rewritten on each merge"
        blob embedding "of summary, searched by match"
        text embedding_model
        int effort "1-5"
        int cost "1-5"
        timestamp described_at
        text status_description "staff: where it stands now"
        text plan "staff: what will be done"
        date plan_due_at "staff: when we expect it fixed"
        uuid plan_updated_by FK "USER"
        timestamp plan_updated_at
        uuid merged_into_group_id FK "set once, never cleared"
        float merge_distance "NULL on a merged group means staff merged it by hand"
        timestamp merged_at
        uuid recurrence_of_group_id FK "previous occurrence of the same thing"
        timestamp created_at
    }
    PROBLEM_EVENT {
        int seq PK
        uuid problem_group_id FK
        text action "created | assigned | accepted | rejected | escalated | nudged | closed | reopened | merged"
        text resolution "for closed: fixed | wont_fix | not_municipal | private_property | duplicate | not_found"
        text image_path "for closed: optional proof photo"
        text fix_type "for closed: permanent | temporary | none"
        date fix_expected_until "for closed: how long a temporary fix should hold"
        text actor_type "system | ai | user | citizen"
        uuid actor_user_id FK
        uuid job_id FK
        uuid department_id FK "for assigned"
        text suggested_next_text "for rejected"
        text public_note "why, in citizen words; closing note on closed"
        text internal_note "why, for staff; internal close notes"
        timestamp created_at
    }
    CATEGORY {
        int id PK
        text domain
        text name
        text description
        int default_pain
        int default_effort
        int default_cost
        int group_radius_m
        int silence_hours "while being fixed, new reports join quietly"
        int stale_hours "right after a close, new reports are probably stale"
        bool recurs "can the same thing normally break again"
        blob embedding
        text embedding_model
        text source "seed (NULL) or llm"
        text created_at "set for llm rows"
    }
    DEPARTMENT {
        uuid id PK
        text name
        text contact_email "shared team inbox"
        text contact_phone "shared team line"
        text description
    }
    COMMENT {
        uuid id PK
        uuid problem_group_id FK
        uuid user_id FK "staff only, never a citizen"
        text visibility "internal | public"
        text body
        text image_path "optional photo, e.g. new bin"
        timestamp created_at
    }
    USER {
        uuid id PK
        uuid department_id FK
        text name
        text email
    }
    AI_JOB {
        uuid id PK
        uuid report_id FK
        uuid problem_group_id FK
        text kind
        text status
        text model
        int priority
        int attempts
        timestamp run_after
        timestamp locked_until
        text input
        text output
        text error
        timestamp created_at
        timestamp finished_at
    }
```

## The rule: every value lives in exactly one place

Nothing is cached or stored twice.

| Table | Holds | Changes? |
|---|---|---|
| `REPORT` | What one person saw: photo, location, notes, AI summary, **their category and pain**. | Written once by triage, then frozen. |
| `PROBLEM_GROUP` | What the problem **is**: category, title, summary, embedding, effort, cost, staff status description and plan, merge target. | Overwritten as the AI or staff learn more. Only the latest version matters. |
| `PROBLEM_EVENT` | What **happened** to it: assigned, accepted, rejected, escalated, closed, reopened. | Append-only ledger. The latest event (highest `seq`) is the current status. |
| `COMMENT` | Staff discussion: internal work notes or public comments. Citizens cannot comment. | Append-only. |
| `AI_JOB` | Queue of AI work (summarize, embed, triage, match, describe, route, map_suggestion, research). | Mutable work state. Results are written to the tables above. |

## Lifecycle

1. A citizen submits a report. This creates a `REPORT`, a new `PROBLEM_GROUP` for it, and a `created` event.
2. **Summarize + embed.** The AI writes `ai_summary` in a fixed template (object, problem, severity cues, setting) from the photo and the notes, then embeds only that summary. A photo-only report and a detailed report therefore produce comparable vectors.
3. **Triage.** Category = the nearest `CATEGORY.embedding`. Unless the nearest distance is under 0.10, the top 100 categories by embedding go to d1-3b (descriptions shortened, then least-similar categories dropped, to stay under ~24k tokens; on HTTP 400 the least similar quarter is dropped and the call retried, max 5 tries, then the nearest embedding wins) as one `choice` question with an escape option "none of these" (constants in `app/worker/categorize.py`). An existing category is accepted only if p1 >= 0.90, p1 - p2 >= 0.40 and the top is not the escape option. Anything else (or no categories at all) goes to the phone LLM, which reuses one of them or writes a new category (structured output, validated in code, max 20 new per hour, never for spam; invalid output, or the phone down on the last attempt, falls back to the nearest). New rows get `source = 'llm'` and `created_at`; the setup catalogue page flags them "AI-created" so staff can review them. The creation is logged in the worker output (events are append-only and have no suitable action). Pain = the category's `default_pain`, adjusted by at most ±2. Both are stored on the report.
4. **Match.** Compare against live groups in the same category, within the category's `group_radius_m` of the group's first report, by embedding distance. If one is very close, **the older group wins**: the new group's `merged_into_group_id` is set.
5. **Describe.** The AI rewrites the surviving group's title, summary, embedding, effort and cost from all its reports.
6. **Route.** Confident → `assigned`. Not confident → research job. Still not sure → `escalated` (the human router queue).
7. The department accepts, or rejects with free-text "try next" (`suggested_next_text`). A `map_suggestion` job maps that text to a department and assigns again.
8. **Close.** A `closed` event with a `resolution` (fixed, wont_fix, not_municipal, private_property, duplicate, not_found), a public closing note, internal close notes and an optional proof photo. A later `reopened` event makes the group live again.

A new report can join a group that is already being handled. The citizen then immediately sees the report count, the department, the plan, `plan_due_at` and the latest public comments.

## Re-reports, stale reports, silence and recurrence

Each category has three settings:

| Setting | Meaning | Toilet | Street light | Pothole |
|---|---|---|---|---|
| `silence_hours` | While it's being fixed, new reports join quietly for this long after the department was last told | 4 h | 72 h | 7 d |
| `stale_hours` | Right after a close, a new report is probably stale (the person saw it before the fix) | 1 h | 24 h | 48 h |
| `recurs` | Can the same thing normally break again? | yes | yes | no |

The values above are examples; `seed/categories.csv` does not have them yet.

When closing, staff record `fix_type` (permanent, temporary, none) and, for a temporary fix, optionally `fix_expected_until`.

What happens when a new report matches a group (recorded once on `REPORT.intake`):

| Group state | Outcome | Department notified? |
|---|---|---|
| Open, not yet accepted | Joins; pain sum and priority go up | Only through queue order |
| Being fixed, within silence time | Joins silently | No |
| Being fixed, silence time over | Joins + `nudged` event ("still reported after 4 h"); silence restarts | Yes, once |
| Closed, within stale window | Citizen is asked "Fixed 40 min ago. Is it broken again?" No or no answer → `stale`, attached silently. Yes → handled like the rows below | No, unless "yes" |
| Closed with a temporary fix | `reopened` | Yes |
| Closed with a permanent fix, `recurs` = yes | New group with `recurrence_of_group_id` pointing to the old one | Yes, as a new problem |
| Closed with a permanent fix, `recurs` = no | `reopened`: the fix didn't hold | Yes |

Silence is computed (last `assigned` or `nudged` event + `silence_hours`); no timer is stored. The recurrence chain ("this toilet clogged 5 times this month") is a signal that a permanent fix is needed and is available to the dashboard sort.

## Derived values (computed, never stored)

| Question | Answer |
|---|---|
| Which group is my report in? | Start at `REPORT.problem_group_id` and follow `merged_into_group_id` to the end. |
| Is a group live? | `merged_into_group_id` is null and the latest event is not `closed`. |
| Report count | Reports whose group chain ends at this group. |
| Group pain | Sum of those reports' `pain` (= average × count). |
| Status shown | Looking for an owner: created, assigned, rejected, escalated. With the department: accepted. Closed: closed. |
| Citizen journey | Public event notes + public comments + plan and status description, in time order, across the group chain. |

## Sorting

No score is stored. The dashboard reads a read-only view, `problem_queue`, with one row per live group: department, status, category, report count, pain sum/avg/max, effort, cost, first and last report time, assigned time, reject count and location. Anna Marie owns the ranking function. Placeholder until then: `pain_sum / (effort + cost)`.

## Seed data

[`seed/categories.csv`](../seed/categories.csv): 100 demo categories in 10 domains, each with default pain (1–10), effort (1–5), cost (1–5) and a grouping radius in metres. The radius is how far apart two reports can be and still be the same problem (10 m for a manhole cover, 200 m for a polluted river).

## Open questions

- Undo (split) of a manual merge is not supported yet.
- Should we keep old versions of the AI group summary and the staff plan, or is the latest enough?
- Can staff change a group's category, effort or cost, and how is that recorded?
- Can a human split a wrongly merged report back out of a group?
- Reports only match within the same category. What if the AI puts two reports of the same thing in different categories?
- Category choice: embedding distance only, or an LLM picks from the 5 nearest?
- Should matching widen the radius by the report's `accuracy_m`?
- Fill in `silence_hours`, `stale_hours` and `recurs` for all 100 categories.
- External contacts (contractors, utility companies) on a problem group?
- Can staff from other departments comment on a problem they don't own?
- Staff sign-in method (magic link or password).
