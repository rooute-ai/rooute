# ADR 0001: Structured output everywhere

- Status: accepted
- Date: 2026-12-04
- Deciders: Martin

## Context

Rouute's pipeline chains steps: summarise, embed, triage, match, route. Each step reads what the previous one wrote. Free-text model output cannot be checked, compared or acted on without guessing, so it breaks automation. This is a hackathon MVP, so the rule has to be cheap to follow.

## Decision

Whenever a model, API or worker produces something another step reads, it is structured output, not prose.

- **Model calls:** request a JSON schema (`response_format`, JSON mode or constrained decoding) and validate the result in code. Never regex a free-text answer. A reply that fails validation is a failed job: retry, then fall back, never guess.
- **Decisions** (category, routing, confident vs escalate): typed answers with probabilities (`choice`, `noul`, `score`), as in the Jev / `d1-3b` `/v1/systemone` format (see `docs/decision-model.md`).
- **Summaries:** keep the template as separate fields (object, problem, severity cues, setting) and render text from them for humans.
- **Storage:** one value per column and enums for closed sets (`intake`, `action`, `resolution`). JSON only for the `AI_JOB` `input`/`output` payloads.
- **Between agents and workers:** JSON or files with a defined shape, not chat summaries.
- **Free text** is allowed only for humans: citizen notes, public and internal notes, comments. Everything derived from it is structured.
- A place that cannot be structured says why in a code comment (`shortcut: ...`).

## Consequences

- Workers can validate, retry and fall back without parsing prose.
- Small models (lfm3-1.7b) may need constrained decoding or few-shot prompts to hit a schema reliably; measure it.
- The summary column becomes several fields; `ai_summary` text is rendered from them.
