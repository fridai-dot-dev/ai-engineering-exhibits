# LLM Batch Reliability

From the analysis pipeline of Stoa, a sovereign consultation-analysis
platform I co-developed for a NZ research firm (private repo; my
authorship: this module is mine, built on a fork of UK i.AI's
open-source Consult).

What it does: processes thousands of free-text responses through LLM
calls with production reliability:

- **Token-aware batching** (tiktoken): batches sized by token budget,
  oversized rows chunked.
- **Integrity check**: every input `response_id` must appear in the
  output; missing IDs are re-queued, never dropped.
- **Staged retries**: tenacity exponential backoff at transport level;
  failed rows re-run at `batch_size=1` with progressively stricter
  strict-JSON prompting; `pydantic.ValidationError` triggers the rerun
  path.

Prompt bodies are redacted (client IP); orchestration is the exhibit.
