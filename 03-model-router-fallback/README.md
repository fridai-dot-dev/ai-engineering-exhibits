# Multi-Provider Model Router

From FridaiOS, my personal agent platform. An ordered fallback chain
across OpenRouter / Ollama Cloud / CLI providers with:

- JSON-schema validation of every response; strict-reprompt retry loop
  on validation failure.
- Per-surface model gating (autonomous workflows run free models only:
  a deliberate cost-governance rule).
- Structured `Attempt`/`RouteResult` records; durable retry-payload
  queue when every provider is exhausted (work is paused, not lost).
- `tokenlog.py`: append-only per-call token/cost ledger (flock-guarded
  for concurrent stages), my hand-rolled equivalent of Langfuse-style
  trace/cost logging.
