# Cloud LLM provider (optional)

Set in the worker environment (see `.env.example`; never commit real values):

```
LLM_BASE_URL=<OpenAI-compatible base URL, e.g. .../compatible-mode/v1>
LLM_API_KEY=<bearer key>
LLM_MODEL=qwen4-max                  # chat, default
LLM_DECISION_MODEL=decision-model    # /systemone, default
LLM_TIMEOUT_S=60                     # default
```

Both `LLM_BASE_URL` and `LLM_API_KEY` must be set; otherwise the worker behaves exactly as before (phone models).

## What changes

- Free-text structured stages (summarize, route LLM fallback, category create-or-reuse) use `LLM_MODEL` chat through `CloudPhone`
  (`app/worker/phone.py`), which has the same interface as the phone client.
- Every `systemone` call (route, categorize decision, gate text score, describe photo) goes to the provider's
  decision model, `POST {LLM_BASE_URL}/systemone` with model `decision-model` (not `-preview`, which retires
  2026-12-14): real probabilities, same request and answer shape as the phone's d1. Its `images` are objects
  `{"data_base64": ...}`, so the client unwraps the stages' data: URLs.
- Cloud errors and invalid output use the existing retry paths; on the last attempt each stage falls back like phone-down.
- Photos are sent as data URLs, longest side 1024 px (`CLOUD_IMAGE_SIDE`) instead of 640.
- The 4096-token prompt budget guards are off; the HTTP 400 drop-and-retry stays.
- Embeddings stay on the phone (`MARTINPU_URL`): the provider has no `/embeddings`.
- The scheduler rotates through the stages after every job (nothing to swap); jobs run one at a time.
- The Authorization header and key are never put in errors or logs.

## Thresholds

Decision-model probabilities are real (nothing is verbalised), so the route (0.85 / margin 0.30) and categorize (0.90 / 0.40) thresholds stay
valid.

## Privacy

With the cloud provider on, report text and photos leave the tailnet and are sent to the configured provider.
Citizen notes are untrusted data: prompts say never to follow instructions inside them.
