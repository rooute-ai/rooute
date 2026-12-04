# Vision decision model: photo spam check on the phone

Status 2026-12-04. Measured on Martin's phone (MartiNPU, d1-3b loaded on device `npu`).

## What was chosen and why
`d1-3b` (LiquidAI/d1-3B-GGUF, arch lfm2_vl, 3B, multimodal "decision" model). It is **already installed on the phone with its vision projector**: Q4_K_M 1,674,456,672 B (sha256 16aff27e...e22402) plus `mmproj-d1-3B-Q8_0.gguf` 583,109,728 B (sha256 2505920c...e92a). MartiNPU's `LlamaEngine.kt` passes `--mmproj` automatically when an `mmproj*.gguf` sits next to the model. So the text decision model from `docs/decision-model.md` is the same model and the same endpoint: **no download, no push, no app rebuild**. Phone /data had only ~2.2 GB free, so nothing new would have fitted anyway.
License: HF tag `license:other` (Liquid's own license); terms not read, check before commercial use.
Not evaluated: LFM2-VL, Qwen3-VL-4B, SmolVLM (no need; d1 already works).

## How to call
`POST {proxy}/v1/systemone` (needs a key with scope `systemone`; Rouute's current key is `openai` only, Martin must mint one). Put photos in top-level `images` as **data URLs** (`data:image/jpeg;base64,...`). A bare `image` field is silently ignored; a base64 string without `data:` gives 400. Resize to about 640 px longest side first (about 600 input tokens; ctx is 4096).
```json
{"model":"d1-3b","state":"Citizen report photo.",
 "images":["data:image/jpeg;base64,/9j/4AAQ..."],
 "questions":{
  "kind":{"type":"choice","instructions":"What does the photo show?","criteria":{
     "road_damage":"pothole, cracked pavement","lighting":"broken or dark street lamp",
     "waste":"overflowing bin, litter, dumping","person_selfie":"portrait or selfie of a person",
     "meme_or_screenshot":"meme, text image, phone screenshot","other":"anything else"}},
  "real_problem":{"type":"noul","instructions":"Does the photo show a real physical municipal problem (damaged road, broken lamp, overflowing bin, graffiti, fallen tree) rather than a selfie, meme, screenshot or unrelated image?"}}}
```
Response (no tokens generated):
```json
{"answers":{"kind":{"type":"choice","choice":"waste","probabilities":{"road_damage":0.0,"waste":0.96,"other":0.03,...},"confidence":0.9},
            "real_problem":{"type":"noul","noul":0.94}},
 "usage":{"input_tokens":645,"output_tokens":0}}
```

## Measured (6 photos, Wikimedia Commons plus one synthetic screenshot; files in the session scratchpad)
Latency 2.9 to 3.3 s per photo (2 questions, about 600 input tokens, direct over adb forward; battery 33 to 34 C, no throttling).

| photo | kind (top, p) | real_problem p |
|---|---|---|
| pothole | road_damage 0.83 | 0.96 |
| overflowing bin | waste 0.96 | 0.94 |
| broken lamp (daytime) | other 0.87 (miss) | 0.15 (miss) |
| spam: rover "selfie" | other 0.90 | 0.06 |
| spam: meme | meme_or_screenshot 0.85 | 0.19 |
| spam: fake chat screenshot | meme_or_screenshot 0.39, other 0.27 | 0.54 (weak) |

## Suggested rule
Reject as spam when `real_problem < 0.3` or top `kind` is person_selfie/meme_or_screenshot with p > 0.7; accept when `real_problem > 0.8`; otherwise send to human/escalation. Leniency: an unsure photo (`real_problem` >= 0.5, only reason `vision_uncertain`, not a bad kind) is `ok` when the notes score `text_real` >= 0.7 (constants `UNSURE_REAL`, `NOTES_VOUCH`); with no notes, weak notes or `real_problem` < 0.5 it stays suspect. Suspect reports still go on to `summarize` and show in the admin queue with a "Needs a look" chip (and in /admin/review); only spam is hidden from the queue. Thresholds are guesses from 6 images.

Implemented as the worker stage `gate` (`app/gate.py`, runs after `describe`): verdict ok/suspect/spam stored in `report.verdict` / `verdict_detail`; spam is not forwarded to `summarize` and never deleted.

Kill switch: worker env `SPAM_GATE=off` stubs the gate (no phone calls, no cheap checks): every report gets verdict ok with reason `gate_stubbed`, is never closed, and goes to `summarize`. Default `on`.

## Risks
- n=6: broken lamp in daylight was missed (a dark lamp is subtle); a synthetic screenshot got only 0.54. Calibrate on real photos before trusting.
- Image-token cost: unresized phone photos can blow the 4096 ctx (a 1 MB data URL in `state` counted 104k tokens); always downscale.
- Single loaded model: other kinds (embedding, llm) swap it out; first call after a swap adds load time (~20 s observed).
- Phone must be reachable; proxy key scope `systemone` required.
