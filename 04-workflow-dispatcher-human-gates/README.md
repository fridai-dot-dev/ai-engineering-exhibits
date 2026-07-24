# Workflow Dispatcher with Human Gates

The orchestration engine of my agent platform. `dispatcher.py` runs
staged workflows (numbered stages, each emitting a `STAGE_RESULT` line)
with exit-code semantics: ok / skipped / partial / failed / **paused**.
"Paused" is how human approval gates halt an autonomous run for review.
`route.py` is the sibling HTTP layer: resilient provider calls
(429→advance, timeout→retry-once, schema-validate→strict re-emit) with
per-attempt token logging.

Equivalent constructs in LangGraph terms: stages ≈ nodes, the run state
file ≈ graph state, paused ≈ interrupt/checkpoint, skills ≈ tools. See
the equivalence diagram on my portfolio hub.
