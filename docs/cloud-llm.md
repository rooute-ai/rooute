# Cloud LLM provider (optional)

Set in the worker environment (see `.env.example`; never commit real values):

```
LLM_BASE_URL=<OpenAI-compatible base URL, e.g. .../compatible-mode/v1>
LLM_API_KEY=<bearer key>
LLM_MODEL=qwen4-max                  # chat + vision, default
LLM_DECISION_MODEL=decision-model    # /systemone, default
LLM_TIMEOUT_S=60                     # default
```

Both `LLM_BASE_URL` and `LLM_API_KEY` must be set; otherwise the worker behaves exactly as before (phone models).

## What changes

- Chat stages (summarize, route LLM fallback, category create-or-reuse) use `LLM_MODEL` through `CloudPhone`
  (`app/worker/phone.py`), which has the same interface as the phone client.
- Text-only `systemone` calls (route, categorize decision, gate text score) go to the provider's real decision model,
  `POST {LLM_BASE_URL}/systemone` with model `decision-model` (not `-preview`): real probabilities, no tokens generated.
- A `systemone` call carrying images (describe) cannot use that endpoint, which rejects data: URLs. The vision LLM
  answers it via chat with a strict json_schema: probabilities are verbalised; code checks the keys match the
  criteria exactly, values are 0..1 and sum to about 1, normalises, and raises `PhoneError` otherwise.
- Cloud errors and invalid output use the existing retry paths; on the last attempt each stage falls back like phone-down.
- Photos are sent as data URLs, longest side 1024 px (`CLOUD_IMAGE_SIDE`) instead of 640.
- The 4096-token prompt budget guards are off; the HTTP 400 drop-and-retry stays.
- Embeddings stay on the phone (`MARTINPU_URL`): the provider has no `/embeddings`.
- The scheduler rotates through the stages after every job (nothing to swap); jobs run one at a time.
- The Authorization header and key are never put in errors or logs.

## Thresholds

Decision-model probabilities are real, so the route (0.85 / margin 0.30) and categorize (0.90 / 0.40) thresholds stay
valid. Only the photo question (describe) has verbalised probabilities.

## Privacy

With the cloud provider on, report text and photos leave the tailnet and are sent to the configured provider.
Citizen notes are untrusted data: prompts say never to follow instructions inside them.
