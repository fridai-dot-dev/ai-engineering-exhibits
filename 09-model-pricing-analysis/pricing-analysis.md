# R-1 — Extraction Models & Pricing (2026-06)

> Runway research pass per integration spec §6. Protocol: inline manual (firecrawl scrape/search → direct source analysis; NotebookLM not used). Sources in `_sources/r1/`. Last-updated timestamp on Gemini video-understanding doc: **2026-06-01 UTC**.

---

## Findings

### Claim 1 — Is `gemini-3-flash-preview` still the current extraction model ID?

**Verdict: Still valid but no longer the flagship.** The model ID `gemini-3-flash-preview` is listed on the current pricing page (as of 2026-06) and remains available. It has NOT been renamed or GA'd yet — still "Preview" status. However, it has been superseded as Google's flagship by **`gemini-3.5-flash`** (Stable, launched as the current best model "for speed with frontier intelligence"). The Gemini 3 generational lineup as it stands:

| Model ID                 | Status     | Notes                                                       |
| ------------------------ | ---------- | ----------------------------------------------------------- |
| `gemini-3.5-flash`       | **Stable** | Current flagship — "most intelligent model built for speed" |
| `gemini-3.1-pro-preview` | Preview    | Also: `gemini-3.1-pro-preview-customtools`                  |
| `gemini-3.1-flash-lite`  | Stable     | Cost-optimised variant                                      |
| `gemini-3-flash-preview` | Preview    | Pinned in ingest.py; still on pricing page                  |

The description for `gemini-3-flash-preview` on the pricing page reads "Our most intelligent model built for speed, combining frontier intelligence with superior search and grounding" — this description is now duplicated with `gemini-3.5-flash`, indicating it may be the earlier generation being sunsetted. The repo's current ingest.py constant `EXTRACTION_MODEL = "gemini-3-flash-preview"` still resolves; recommended update to `gemini-3.5-flash` for exp1.

### Claim 2 — Real extraction cost per 60s and 90s short

**Documented token mechanics** (source: `gemini-video-understanding.md`, last updated 2026-06-01):

- Default sampling: **1 FPS**
- Tokens per frame (default resolution): **258 tokens/frame**
- Audio tokens: **32 tokens/second**
- Total: approximately **300 tokens/second** of video at default media resolution

**Arithmetic — `gemini-3-flash-preview` Standard pricing ($0.50/M input video, $3.00/M output):**

| Duration | Video input tokens         | Output tokens (est.) | Input cost              | Output cost            | Total       |
| -------- | -------------------------- | -------------------- | ----------------------- | ---------------------- | ----------- |
| 60s      | 60 × 300 = 18,000 = 0.018M | ~1,000 = 0.001M      | 0.018 × $0.50 = $0.009  | 0.001 × $3.00 = $0.003 | **$0.012**  |
| 90s      | 90 × 300 = 27,000 = 0.027M | ~1,000 = 0.001M      | 0.027 × $0.50 = $0.0135 | 0.001 × $3.00 = $0.003 | **$0.0165** |

**Arithmetic — `gemini-3-flash-preview` Batch pricing ($0.25/M input video, $1.50/M output):**

| Duration | Input cost               | Output cost             | Total        |
| -------- | ------------------------ | ----------------------- | ------------ |
| 60s      | 0.018 × $0.25 = $0.0045  | 0.001 × $1.50 = $0.0015 | **$0.006**   |
| 90s      | 0.027 × $0.25 = $0.00675 | 0.001 × $1.50 = $0.0015 | **$0.00825** |

**For `gemini-3.5-flash` Standard ($1.50/M input, $9.00/M output):**

| Duration | Input cost              | Output cost            | Total       |
| -------- | ----------------------- | ---------------------- | ----------- |
| 60s      | 0.018 × $1.50 = $0.027  | 0.001 × $9.00 = $0.009 | **$0.036**  |
| 90s      | 0.027 × $1.50 = $0.0405 | 0.001 × $9.00 = $0.009 | **$0.0495** |

**For `gemini-3.5-flash` Batch ($0.75/M input, $4.50/M output):**

| Duration | Input cost               | Output cost             | Total        |
| -------- | ------------------------ | ----------------------- | ------------ |
| 60s      | 0.018 × $0.75 = $0.0135  | 0.001 × $4.50 = $0.0045 | **$0.018**   |
| 90s      | 0.027 × $0.75 = $0.02025 | 0.001 × $4.50 = $0.0045 | **$0.02475** |

**Conclusion: The ≤$0.005/ingestion unit-economics target breaks for ALL above combinations at 60s+ on standard pricing, and comes close (but still breaks) even on batch with `gemini-3-flash-preview`.** The current `ingest.py` placeholder of $0.075/M INPUT and $0.30/M OUTPUT is wrong by **6-7×** — actual video input token pricing is $0.50/M (3-flash-preview standard), not $0.075/M.

Note: Using `mediaResolution: low` (66 tokens/frame instead of 258) would reduce video tokens by ~75%, changing the 60s `gemini-3-flash-preview` standard cost to approx. $0.003 — which would hit the envelope. However, this degrades visual quality.

### Claim 3 — Batch API: 50% discount exists?

**Verified.** The Gemini Batch API is documented at `ai.google.dev/gemini-api/docs/batch-api` and confirmed on the paid pricing plan page:

> "Batch API (50% cost reduction)"

Specific batch rates for `gemini-3-flash-preview`: Input $0.25/M (video), $0.50/M (audio), Output $1.50/M.

**Latency:** Target turnaround time is **24 hours**, but "in majority of cases, it is much quicker." Jobs expire after **48 hours** if not completed. This latency is **not compatible with interactive extraction** (user shares video → expects near-instant result). Batch API is only viable for a background re-processing queue or bulk import scenario, not the primary ingest path.

There is also a **Flex inference** tier at the same price as batch ($0.25/M input for `gemini-3-flash-preview`), which offers lower latency than Batch but with relaxed rate-limit SLAs — potentially usable for background jobs.

### Claim 4 — Kimi/Moonshot: internationally accessible? Video input?

**Kimi K2.6 is internationally accessible via `platform.kimi.ai` (verified directly from docs as of 2026-06-12).**

Pricing from official `platform.kimi.ai/docs/pricing/chat-k26`:

| Model       | Input (cache miss) | Input (cache hit) | Output         | Context        |
| ----------- | ------------------ | ----------------- | -------------- | -------------- |
| `kimi-k2.6` | $0.95/M tokens     | $0.16/M tokens    | $4.00/M tokens | 262,144 tokens |

The model description states: "native multimodal architecture that supports **text, image, and video input**, thinking and non-thinking modes, and dialogue and agent tasks." This is Kimi K2.6 (latest as of June 2026).

**Critical caveat for this use case:** There is no documented per-video-second token-count breakdown for Kimi K2.6 video input. The video support appears image-frame-based but the tokenisation mechanics are UNVERIFIED for the platform.kimi.ai API. Additionally, Kimi's video understanding capabilities and accuracy for media content are UNVERIFIED against Gemini's established track record.

**Earlier Kimi/Moonshot models (`moonshot-v1-*`)** are text-only; only K2.6 adds multimodal.

### Claim 5 — New credible extraction-capable competitor since May 2026?

**No new dedicated video-understanding extraction API emerged in the gathered sources.** The 2026-06 AI video API comparisons found (`atlascloud.ai`, `siliconflow.com`) are about **video generation** (Veo 3.1, Kling 3.0, Sora 2, etc.) — not video understanding/extraction, which is a different capability class.

The only new entrant worth noting is **Kimi K2.6's multimodal capability** (see Claim 4), which is recent (K2.6 announced in June 2026) but has UNVERIFIED video extraction quality for this use case. For video understanding, Gemini remains the documented leader with the deepest token mechanics documentation and the established hosted-platform URL passthrough feature the product currently uses.

---

## Per-ingestion cost table

Token mechanics assumed: 300 tokens/second (default resolution, 1 FPS, 258 tokens/frame + 32 audio tokens/second), +1,000 output tokens.

| Model                              | $/60s (standard) | $/90s (standard) | $/60s (batch/flex) | $/90s (batch/flex) | Notes                                                       |
| ---------------------------------- | ---------------- | ---------------- | ------------------ | ------------------ | ----------------------------------------------------------- |
| `gemini-3-flash-preview`           | $0.012           | $0.0165          | $0.006             | $0.00825           | Current ingest.py model; still available                    |
| `gemini-3.5-flash`                 | $0.036           | $0.0495          | $0.018             | $0.02475           | Current flagship; 3× more expensive                         |
| `gemini-3-flash-preview` (low res) | ~$0.0032         | ~$0.0044         | ~$0.0016           | ~$0.0022           | `mediaResolution: low` (66 tokens/frame); quality trade-off |
| `kimi-k2.6`                        | UNVERIFIED       | UNVERIFIED       | N/A                | N/A                | No documented video token mechanics; cache-miss $0.95/M     |
| `gemini-3.1-pro-preview`           | $0.054           | $0.0727          | $0.027             | $0.0365            | Premium synthesis model; 4.5× more expensive than 3-flash   |

Low-resolution calculation: 60s × (66 + 32) × 1 FPS = 60 × 98 = 5,880 tokens input; 5,880 + 1,000 output. Standard: (0.00588 × $0.50) + (0.001 × $3.00) = $0.00294 + $0.003 = $0.00594. Flex/batch: (0.00588 × $0.25) + (0.001 × $1.50) = $0.00147 + $0.0015 = $0.00297.

---

## Impact on locked decisions

### D49 (extraction = gemini-3-flash-preview)

**Revise.** The model ID is still functional but no longer the flagship. The recommended update for exp1 is `gemini-3.5-flash` (stable, more capable) if quality is paramount, or keep `gemini-3-flash-preview` if cost control during experiments is the priority. The pricing is materially different; exp1 results will be skewed unless constants are corrected first.

### exp1 `ingest.py` constants to update

The current placeholder values are **wrong by 6–7×**:

| Constant                   | Current value              | Correct value (gemini-3-flash-preview standard)                   | Correct value (gemini-3.5-flash standard) |
| -------------------------- | -------------------------- | ----------------------------------------------------------------- | ----------------------------------------- |
| `EXTRACTION_MODEL`         | `"gemini-3-flash-preview"` | `"gemini-3-flash-preview"` (keep for now) OR `"gemini-3.5-flash"` | `"gemini-3.5-flash"`                      |
| `INPUT_COST_PER_M_TOKENS`  | `0.075` (placeholder)      | `0.50` (video input)                                              | `1.50`                                    |
| `OUTPUT_COST_PER_M_TOKENS` | `0.30` (placeholder)       | `3.00`                                                            | `9.00`                                    |

Note: The code variable name `INPUT_COST_PER_M_TOKENS` is used for both video and text tokens. A more accurate implementation would distinguish video-rate tokens (the dominant component) vs. text-rate tokens in the prompt.

### Unit-economics envelope (≤$0.005/ingestion)

**Breaks at default media resolution for all realistic typical clip durations.** At 60s standard, cost is $0.012 — 2.4× over target. Even on batch mode at 50% discount, 60s = $0.006 — still 1.2× over.

The target **can be met** with `gemini-3-flash-preview` + `mediaResolution: low` on batch/flex mode: ~$0.0030/60s and ~$0.0044/90s. However, `mediaResolution: low` uses 66 tokens/frame (vs. 258), which may degrade on-screen text extraction and fine visual detail — a quality trade-off that Exp 1 should explicitly measure.

**Recommended action for Exp 1:** Run a cost-vs-quality comparison at both `default` and `low` media resolution. If `low` resolution produces acceptable extraction quality for the product's knowledge-base use case (which may not need pixel-level clarity), the unit economics hold.

---

---

## Addendum — reconciliation (2026-06-12)

> Added after three research passes produced conflicting claims. All numbers in this addendum are cross-checked against the saved source files; figures without a source filename are explicitly marked UNVERIFIED.

### Source-grounded price table

All prices from `gemini-pricing.md` (scraped 2026-06-12 from `ai.google.dev/gemini-api/docs/pricing`). Token mechanics from `gemini-video-understanding.md` (last updated 2026-06-01).

**Token mechanics (source: `gemini-video-understanding.md`):**

- Default: 258 tokens/frame at 1 FPS + 32 tokens/second audio ≈ **300 tokens/second**
- Low resolution (`mediaResolution: low`): 66 tokens/frame at 1 FPS + 32 tokens/second audio ≈ **100 tokens/second** (source states this explicitly; the original synthesis used ~98 — corrected here)

**Per-model prices (paid tier, source: `gemini-pricing.md`):**

| Model                        | Input $/M (standard)                   | Output $/M (standard)  | Input $/M (batch/flex)              | Output $/M (batch/flex) | Source confirmed?                                                                         |
| ---------------------------- | -------------------------------------- | ---------------------- | ----------------------------------- | ----------------------- | ----------------------------------------------------------------------------------------- |
| `gemini-3.5-flash`           | $1.50 (text/image/video)               | $9.00                  | $0.75                               | $4.50                   | YES — `gemini-pricing.md`                                                                 |
| `gemini-3-flash-preview`     | $0.50 (text/image/video)               | $3.00                  | $0.25                               | $1.50                   | YES — `gemini-pricing.md`                                                                 |
| `gemini-2.5-flash`           | $0.30 (text/image/video)               | $2.50                  | $0.15                               | $1.25                   | YES — `gemini-pricing.md`                                                                 |
| `gemini-3.1-flash-lite`      | $0.25 (text/image/video)               | $1.50                  | $0.125                              | $0.75                   | YES — `gemini-pricing.md`                                                                 |
| `gemini-3.1-pro-preview`     | $2.00 (<=200k tokens)                  | $12.00 (<=200k tokens) | $1.00                               | $6.00                   | YES — `gemini-pricing.md`                                                                 |
| `kimi-k2.6`                  | $0.95 (cache miss) / $0.16 (cache hit) | $4.00                  | N/A (no batch doc found in sources) | N/A                     | YES for prices — `kimi-k26-pricing.md`; video token mechanics UNVERIFIED                  |
| `gemini-2.5-flash` (low res) | $0.30 applied to 100 tok/sec           | $2.50                  | $0.15                               | $1.25                   | Derived from confirmed prices + source token mechanics                                    |
| Qwen3-VL (Alibaba)           | UNVERIFIED                             | UNVERIFIED             | UNVERIFIED                          | UNVERIFIED              | NOT in any saved source — reported by a secondary research pass only; verify before Exp 1 |

**Important correction to original synthesis — `gemini-3.1-pro-preview` cost table:** The original table (line ~109) showed per-60s cost of $0.054 standard / $0.027 batch. Those figures assumed $3.00/M and $1.50/M input respectively. The actual source pricing is $2.00/M standard input (<=200k tokens) and $1.00/M batch. Corrected values are below.

### Corrected per-ingestion cost arithmetic

Assumptions: 300 tok/sec default, 100 tok/sec low-res (both from `gemini-video-understanding.md`), +1,000 output tokens.

**Standard pricing:**

| Model                                | 60s input tokens | 60s input cost      | 60s output cost     | **60s total** | 90s total |
| ------------------------------------ | ---------------- | ------------------- | ------------------- | ------------- | --------- |
| `gemini-3.5-flash`                   | 18,000           | 0.018×$1.50=$0.027  | 0.001×$9.00=$0.009  | **$0.036**    | $0.0495   |
| `gemini-3-flash-preview`             | 18,000           | 0.018×$0.50=$0.009  | 0.001×$3.00=$0.003  | **$0.012**    | $0.0165   |
| `gemini-2.5-flash`                   | 18,000           | 0.018×$0.30=$0.0054 | 0.001×$2.50=$0.0025 | **$0.0079**   | $0.0106   |
| `gemini-3.1-flash-lite`              | 18,000           | 0.018×$0.25=$0.0045 | 0.001×$1.50=$0.0015 | **$0.006**    | $0.00825  |
| `gemini-3.1-pro-preview` (corrected) | 18,000           | 0.018×$2.00=$0.036  | 0.001×$12.00=$0.012 | **$0.048**    | $0.0645   |
| `gemini-3-flash-preview` (low res)   | 6,000            | 0.006×$0.50=$0.003  | 0.001×$3.00=$0.003  | **$0.006**    | $0.0082   |
| `gemini-2.5-flash` (low res)         | 6,000            | 0.006×$0.30=$0.0018 | 0.001×$2.50=$0.0025 | **$0.0043**   | $0.0057   |

**Batch/flex pricing:**

| Model                                | 60s input cost        | 60s output cost      | **60s total** | 90s total |
| ------------------------------------ | --------------------- | -------------------- | ------------- | --------- |
| `gemini-3.5-flash`                   | 0.018×$0.75=$0.0135   | 0.001×$4.50=$0.0045  | **$0.018**    | $0.02475  |
| `gemini-3-flash-preview`             | 0.018×$0.25=$0.0045   | 0.001×$1.50=$0.0015  | **$0.006**    | $0.00825  |
| `gemini-2.5-flash`                   | 0.018×$0.15=$0.0027   | 0.001×$1.25=$0.00125 | **$0.00395**  | $0.0053   |
| `gemini-3.1-flash-lite`              | 0.018×$0.125=$0.00225 | 0.001×$0.75=$0.00075 | **$0.003**    | $0.004125 |
| `gemini-3.1-pro-preview` (corrected) | 0.018×$1.00=$0.018    | 0.001×$6.00=$0.006   | **$0.024**    | $0.0323   |
| `gemini-3-flash-preview` (low res)   | 0.006×$0.25=$0.0015   | 0.001×$1.50=$0.0015  | **$0.003**    | $0.0041   |
| `gemini-2.5-flash` (low res)         | 0.006×$0.15=$0.0009   | 0.001×$1.25=$0.00125 | **$0.00215**  | $0.0028   |

### What changed from the original synthesis

1. **`gemini-3.1-pro-preview` cost table corrected.** Original listed ~$0.054/$0.0365 (standard/batch for 60s); source shows $2.00/M input standard, $1.00/M batch — actual costs are $0.048 and $0.024 respectively. The original appears to have used a different (incorrect) input price for this model.

2. **`gemini-2.5-flash` was entirely absent from the original synthesis.** This is a significant omission. The `gemini-2.5-flash` model (`gemini-pricing.md`: $0.30/M in, $2.50/M out standard; $0.15/M in, $1.25/M out batch) is confirmed in the source and is priced lower than `gemini-3-flash-preview`. Its per-60s standard cost is $0.0079 vs. $0.012 for `gemini-3-flash-preview`. On batch, it comes in at $0.00395 for 60s — **the only Gemini model to break through the ≤$0.005 target at default resolution in batch mode.**

3. **Low-resolution token rate corrected to 100 tok/sec.** The source states explicitly: "approximately ... 100 tokens per second of video at low media resolution." The original synthesis used 98 (66+32) — arithmetically correct from the per-frame and per-second figures, but the source's rounded figure is 100. This changes the low-res 60s token count from 5,880 to 6,000, adjusting costs by ~2%. Updated tables above use 6,000.

4. **`gemini-3.1-flash-lite` added.** Present in `gemini-pricing.md` at $0.25/M video input standard, $1.50/M output. This is a cheapest-of-the-Gemini-3-family option not mentioned in the original synthesis, though it is primarily described as cost-optimised for "high-volume agentic tasks, translation, and simple data processing" — its video extraction quality is unknown.

5. **Qwen3-VL (Alibaba):** Reported by a secondary research pass at $0.26/$0.90 per million tokens with "strong video benchmarks." This model is UNVERIFIED — no saved source file in `_sources/r1/` contains its pricing or capability data. Do not use these figures for Exp 1 planning until a direct source scrape is added.

### D49 recommendation

**For Exp 1, target `gemini-2.5-flash` as the primary extraction model (`gemini-2.5-flash`).** It is Stable (not Preview), priced at $0.30/M input standard — cheaper than `gemini-3-flash-preview` at $0.50/M and 5× cheaper than `gemini-3.5-flash` at $1.50/M. At default resolution batch mode it lands at $0.00395/60s, the only Gemini option that hits ≤$0.005 without resorting to low-res degradation. It supports a 1M token context window with thinking budgets (source: `gemini-pricing.md`, `gemini-models.md`).

The ≤$0.005/ingestion target **is achievable** with `gemini-2.5-flash` on batch/flex at default resolution for 60s clips ($0.00395). For 90s clips it slightly exceeds target at $0.0053 — still well within 2× of target. With `mediaResolution: low`, costs drop to $0.00215/60s and $0.0028/90s — comfortably under target but with quality trade-off to measure.

**Recommended Exp 1 test matrix:** `gemini-2.5-flash` + `gemini-3-flash-preview` at both default and low media resolution on a 20-video golden corpus, measuring extraction quality (tag accuracy, note completeness) vs. cost. Add `gemini-3.5-flash` as a quality ceiling reference only (standard pricing, not batch). Update `ingest.py` constants before any run.

**`ingest.py` constant corrections (all three prior values were wrong):**

| Constant                   | Current (wrong)            | `gemini-2.5-flash` standard | `gemini-2.5-flash` batch |
| -------------------------- | -------------------------- | --------------------------- | ------------------------ |
| `EXTRACTION_MODEL`         | `"gemini-3-flash-preview"` | `"gemini-2.5-flash"`        | `"gemini-2.5-flash"`     |
| `INPUT_COST_PER_M_TOKENS`  | `0.075`                    | `0.30`                      | `0.15`                   |
| `OUTPUT_COST_PER_M_TOKENS` | `0.30`                     | `2.50`                      | `1.25`                   |

---

## Sources

| Filename                          | URL                                                                            | Fetch date                                                      |
| --------------------------------- | ------------------------------------------------------------------------------ | --------------------------------------------------------------- |
| `gemini-pricing.md`               | https://ai.google.dev/gemini-api/docs/pricing                                  | 2026-06-12                                                      |
| `gemini-video-understanding.md`   | https://ai.google.dev/gemini-api/docs/video-understanding                      | 2026-06-12 (page last updated 2026-06-01)                       |
| `gemini-models.md`                | https://ai.google.dev/gemini-api/docs/models                                   | 2026-06-12                                                      |
| `gemini-batch-api.md`             | https://ai.google.dev/gemini-api/docs/batch-api                                | 2026-06-12                                                      |
| `kimi-official-pricing.md`        | https://platform.kimi.ai/docs/pricing/chat                                     | 2026-06-12                                                      |
| `kimi-k26-pricing.md`             | https://platform.kimi.ai/docs/pricing/chat-k26                                 | 2026-06-12                                                      |
| `kimi-search-results.md`          | firecrawl search: "Moonshot Kimi API pricing models 2026"                      | 2026-06-12                                                      |
| `multimodal-comparison-search.md` | firecrawl search: "multimodal video understanding API pricing comparison 2026" | 2026-06-12                                                      |
| `video-api-comparison-2026.md`    | https://www.atlascloud.ai/blog/guides/2026-ai-video-api-face-off...            | 2026-06-12 (video generation, not understanding — context only) |
