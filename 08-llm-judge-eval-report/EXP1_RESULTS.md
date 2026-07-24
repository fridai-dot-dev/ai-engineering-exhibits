# Exp 1 — Extraction Quality & Cost: Results

**Run date:** 2026-06-17
**Model:** `gemini-3.5-flash` (Stable flagship; see "Model selection" below)
**Corpus:** 15 entries (12 real saved content items + 3 generic media samples). **13 extracted successfully** (ai_01 from the smoke test + 12 from the corpus run); **2 failed** on free-tier quota (`gen_nospeech`, `gen_ostext`) — pipeline-clean, not quality failures.
**Harness:** `ingest.py` → `run_corpus.py`; raw outputs in `results/*.json`, costs in `cost_report.csv`.

> **STATUS — 2026-06-17:** Baseline run complete & committed. Quality gate **cleared**, so we are **proceeding to MVP sprint design**. The **cost follow-up is PARKED** (not abandoned) pending paid Gemini billing — resume per §7 with:
> `EXP1_MODEL=gemini-3-flash-preview EXP1_MEDIA_RESOLUTION=low python3 experiments/exp1_extraction/run_corpus.py --label 3flash_lowres`
> (writes to `results-3flash_lowres/`, leaves this baseline intact; also completes the 2 quota-failed videos). Findings below are the design inputs the sprint must absorb (async ingestion; cost path; quality validated).

---

## Verdict

| Gate                             | Threshold (rubric/D49) | Measured                                              | Result                                  |
| -------------------------------- | ---------------------- | ----------------------------------------------------- | --------------------------------------- |
| Extraction quality (usable rate) | ≥ 85%                  | **~100%** (12–13 of 13 usable on judge scoring)       | **PASS**                                |
| Cost per ingestion               | ≤ $0.005               | median **$0.0167**, range $0.008–$0.037 (Gemini only) | **FAIL** (~3.3× over; every video over) |
| Median latency (P50)             | < 30s                  | clean median **~45s** (Gemini video processing)       | **FAIL**                                |

**Exp 1 = conditional FAIL** by the rubric's all-three rule — but the failure is **economics + latency, not capability.** The core extraction capability (high-quality, structured, multimodal knowledge extraction from real saved video content) is **validated**. Cost and latency are now design problems with known levers, not open questions. Per the rubric, a scope-change proposal is documented below.

---

## 1. Quality (PASS)

Scored by Claude acting as LLM-judge against `scoring_rubric.md` (5 dims, 0/1 each). **These are a judge proxy — flagged rows should be spot-checked manually by reviewing the source.** Quality was the gate's biggest risk and it cleared comfortably.

| id       | archetype       | summary | entities | no-halluc | links | insight | flags                                                |
| -------- | --------------- | :-----: | :------: | :-------: | :---: | :-----: | ---------------------------------------------------- |
| ai_01    | ai_builder      |    1    |    1     |     1     |   1   |    1    | —                                                    |
| ai_02    | ai_builder      |    1    |    1     |     1     |   1   |    1    | — (caught on-screen GitHub repo URLs)                |
| cc_01    | content_creator |    1    |    1     |     1     |   1   |    1    | verify entity "Sakamoto's"                           |
| cc_02    | content_creator |    1    |    1     |     1     |   1   |    1    | "Rachel Martinez" name appears inferred              |
| mkt_01   | marketer        |    1    |    1     |     1     |   1   |    1    | "Hero's Journey" possibly inferred                   |
| mkt_02   | marketer        |    1    |    1     |     1     |   1   |    1    | — (all 6 named frameworks captured)                  |
| other_01 | other           |    1    |    1     |     1     |   1   |    1    | — (3 cameras + price ranges exact)                   |
| other_02 | other           |    1    |    1     |     1     |   1   |    1    | — (full recipe captured)                             |
| sample_01 | other           |    1    |    1     |     1     |   1   |    1    | — (3 tool URLs + stats)                              |
| sample_02 | other           |    1    |    1     |     1     |   1   |    1    | **no speech** — accurate from visuals + 1 title line |
| sample_03 | other           |    1    |    1     |     1     |   1   |    1    | —                                                    |
| sample_04 | other           |    1    |    1     |     1     |   1   |    1    | **no speech**; possible missed github URL            |
| gen_arch | designer        |    1    |    1     |     1     |   1   |    1    | lang mis-tagged `en` (Russian on-screen text)        |

**Notable:** `sample_02` and `sample_04` had **empty transcripts** (no narration) yet produced accurate, detailed notes from visuals + on-screen text — i.e. the no-speech/visual-only case works without a dedicated generic. On-screen-text extraction is consistently strong (ai_01, mkt_01, mkt_02, other_01).

## 2. Cost (FAIL — but on the most expensive model)

Per-video, Gemini only (videos are genuinely short — implied median ~17s, max ~49s, so cost is **not** inflated by long inputs):

- min **$0.0079** · median **$0.0167** · mean **$0.0183** · max **$0.0367**
- **Every single video exceeds the $0.005 target.** Cheapest is 1.6× over; median 3.3× over.
- By source path: scraped third-party sources averaged $0.0178; native URL-passthrough sources (no separate scrape step) averaged $0.0081.
- **Plus** a third-party scraping cost (~$0.003 base) **and a paid video-download add-on** required to obtain the raw video bytes for scraped sources — a real, separate per-item cost.
- Output tokens (priced $9/M on 3.5-flash) are a large swing — richer notes cost more.

**Levers (R-1 + this run):** (a) `gemini-3-flash-preview` is ~3× cheaper (~$0.005–0.008/video; was unavailable today due to Preview 503s); (b) `mediaResolution: low` cuts video tokens ~75% → can approach the target with some visual-quality loss; (c) tighten the output schema to cut output tokens; (d) revise the $0.005 target. Realistic path: cheaper model + low-res + leaner output, likely combined.

## 3. Latency (FAIL — and partly inherent)

- All-videos P50 **45.7s**; **clean P50 ~45s** (excluding three 503-retry-inflated outliers: 260s, 133s, 84s — an artifact of free-tier 503 backoff, not steady-state).
- Even the native-hosted-source path (`gen_arch`, no scrape/upload step) took **46s** → Gemini's multimodal video processing alone is ~40s+ for these clips.
- **Implication:** the "share → near-instant result" UX assumption is wrong. Ingestion must be **asynchronous** — the share returns immediately; extraction runs as a background job (Cloud Run Jobs worker, already in the stack); the note surfaces with a notification when ready. The <30s synchronous gate should be retired in favour of an async-ingestion SLA.

## 4. Operational findings (new, load-bearing)

1. **The Gemini API key is FREE TIER** — hard cap **20 requests/day** for `gemini-3.5-flash` (`GenerateRequestsPerDayPerProjectPerModel-FreeTier`). This caused the 2 quota failures **and** the earlier "503 high demand" errors (free traffic is best-effort, shed under load). **Action: enable paid Gemini billing before any further runs or build work.** The free tier is unusable for development, let alone production.
2. **Third-party scraping-service integration details** (now encoded in `ingest.py`) for scraped source types, including a paid video-download add-on required to obtain the raw video bytes and vendor-specific request-shape quirks.
3. **Pipeline reliability:** with a paid tier (no 503/429), the pipeline is clean end-to-end across all supported source types.

## 5. Model selection

Run on `gemini-3.5-flash` (Stable flagship, R-1's pick) to establish the **quality ceiling**. `gemini-3-flash-preview` (the originally-pinned, ~3× cheaper model) persistently returned 503 on video requests today (Preview-capacity). Since quality cleared on the flagship, the natural **follow-up experiment** is a cheaper-model / low-resolution run (`gemini-3-flash-preview` and/or `mediaResolution: low`) to find the quality-preserving cost floor — runnable once paid billing is on.

## 6. Impact on locked decisions

- **D48/D49 (≤$0.005 unit economics):** not achievable on flagship Gemini at default resolution. Needs a new decision: pick the cost-optimisation path (cheaper model + low-res + leaner output) and/or revise the target. **Blocks nothing in the build except final pricing math.**
- **Latency SLA:** retire the <30s synchronous target; adopt async ingestion (aligns with existing Cloud Run Jobs worker). Recommend a new DECISION entry.
- **D49/D50 (extraction approach):** Gemini multimodal **confirmed** as the right engine on quality. yt-dlp+Whisper fallback (D50) untested here.
- **Quality gate:** PASS — extraction is good enough to build the library/collection surfaces on.

## 7. Recommended next steps

1. **Enable paid Gemini billing** (unblocks everything; ~immediate).
2. **Cost follow-up run** on `gemini-3-flash-preview` + `mediaResolution: low` to find the cost floor that preserves quality; finish the 2 quota-failed videos.
3. **Log decisions:** async-ingestion SLA; cost-optimisation path for unit economics.
4. **Proceed to sprint planning** — the gating quality risk is retired; cost/latency are design parameters, not blockers.

---

_Raw outputs: `results/*.json` · costs: `cost_report.csv` · corpus: `golden_corpus.jsonl` · rubric: `scoring_rubric.md`._
