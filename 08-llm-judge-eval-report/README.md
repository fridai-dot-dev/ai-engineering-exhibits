# LLM-Judge Eval Report + Cost Tracker

A real model-selection experiment: golden corpus, 5-dimension LLM-judge
rubric, and explicit pass/fail gates on quality (≥85% usable), cost
(≤$0.005/item), and latency (P50 < 30s). `cost_tracker.py` is the
harness: per-run cost + latency accumulator with p50/p95 summary and
CSV export. The report's verdict drove the production model choice.
