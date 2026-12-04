# System 1 candidate: `d1-3b` decision model (MartiNPU)

Status 2026-12-04. Facts are from Martin's logs and code; **[unverified]** marks anything not confirmed.

## What it is
- Liquid "d1-3B" **decision model** (GGUF, Q4_K_M 1.67 GB / Q8_0 2.87 GB, plus an mmproj vision file; sources in `~/models/lfm-d1-3b`). Model id `d1-3b`, kind `decision`, installed on Martin's phone (Xiaomi, Snapdragon NPU) in the MartiNPU app, run by llama-server (device npu/gpu/cpu). Default ctx 4096.
- A decision model does **one forward pass** and returns probabilities per option; it generates no tokens (Gateway.kt comment).
- **License: not recorded anywhere in Martin's files. [unverified]** Check the Liquid model card (Liquid models usually ship under their own LFM license, not necessarily Apache or MIT) before any public or commercial use.
- Same API family as Ollama `/v1/systemone` (nimble 9B, clef-flash 9B were tested on it earlier).

## Endpoint
- `POST http://100.126.246.37:8090/v1/systemone` (Oracle proxy, **tailnet only**) forwarding to the phone at 100.81.97.27:8080 over Tailscale. Header `Authorization: Bearer <key>`.
- Auth: proxy key needs scope **`systemone`** (scopes: openai, systemone, sd, audio, admin). Naming `model: "d1-3b"` in the body auto-swaps the loaded model on the phone (one model loaded at a time).
- **Test result (this session):** one read-only call with Rouute's `MARTINPU_KEY` returned **HTTP 403** `key is invalid, expired, or has no 'systemone' scope`. Rouute's key is `openai` only. Needed: a key minted with `--scopes systemone` (`martinpu -t proxy keys mint rouute --scopes systemone --ttl 30d`). No key was minted or changed.

## Request / response format
Request (schema as used in `cli/martinpu` bench, which worked against the phone):
```json
{"model":"d1-3b",
 "state":"There is a large pothole on Main Street near the school.",
 "questions":{
  "dept":{"type":"choice","instructions":"Which department should handle this?",
          "criteria":{"roads":"Potholes, pavement, signs, traffic lights",
                      "waste":"Bins, litter, illegal dumping",
                      "parks":"Trees, playgrounds, green areas",
                      "other":"None of the above or unclear"}},
  "private_property":{"type":"noul","instructions":"Is this on private property?"},
  "urgency":{"type":"score","instructions":"How urgent?","criteria":["Can wait","This week","Dangerous now"]}}}
```
Question types seen: `choice` (criteria = object label->description), `noul` (yes/no style), `score` (criteria = array of anchors). Using an array for choice criteria gave HTTP 400 "choice criteria must be an object" (clef run).
Response: `answers.<q>.choice` (top label) plus per-option probabilities and score confidence; `usage.input_tokens`. Earlier nimble logs record team=billing p=0.985, noul 0.997, score 0.81 with a "low confidence" figure of 0.05. The **exact JSON field names for probabilities are not recorded in the docs I read [unverified]**: print one full response before coding the parser. No logprobs endpoint; probabilities are the confidence signal.

## Measured notes (recorded by Martin's sessions)
- d1-3b Q4_K_M on phone NPU: 3 questions, median ~214 ms, 154 input tokens; billing example answered correctly (0.98). Hybrid CPU/NPU (CPU ~140% of a core). Model swap on first call adds load time (not measured for d1-3b).
- Accuracy on real municipal reports: **none measured.** Only one toy ticket.
- For comparison, nimble 9B (CPU, Ollama): hot ~5.5 s per ticket; input never truncated, 400 if over context.

## Proposed confident / escalate rule (to calibrate)
1. Ask `dept` (choice over the department list from `docs/database.md`, always include `other`) and `private_property` (noul) in one call.
2. Take top probability `p1` and runner-up `p2`.
3. **Confident** (auto-route) if `p1 >= 0.85` and `p1 - p2 >= 0.30` and top label is not `other`.
4. Otherwise **escalate to the research agent** (step 2 of the pipeline); if that also fails, human router.
5. Always escalate: `other`, `private_property` yes, or text under ~5 words.
Thresholds are guesses: calibrate on ~50 labelled demo reports (the 100 demo categories) before the demo.

## Open risks
- **Key scope**: Rouute's key lacks `systemone`; needs Martin to mint one.
- **Availability**: depends on Martin's phone being on and reachable on Tailscale (reachability was flaky on 2026-12-03) and on the tailnet-only proxy. A hackathon judge's machine or a Docker deploy elsewhere cannot reach it. Need a fallback (a hosted small LLM or Ollama on the laptop) and a "no System 1, go straight to research agent/human" path.
- **License** unverified (above); **single-model phone**: other apps (sd, tts) swapping the model causes cold-start latency.
- Probabilities from a 3B model may be overconfident; non-English reports (Czech, etc.) untested. Citizen text is sent over Tailscale to the phone: fine for demo, check privacy for real municipalities.
- Response field names unverified; context 4096 tokens limits long reports and many departments.
