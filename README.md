# AI Engineering Exhibits: Bart Lind

Curated, sanitized excerpts from production and pilot AI systems I have
built or extended: consultation/feedback-analysis pipelines, grounded RAG
chatbots, a personal agent platform ("harness"), and supporting
infrastructure. Full repos are private (client and product IP); each
folder here is a self-contained exhibit with a README covering what it
is, what it demonstrates, and exactly what I authored.

Portfolio hub: https://bart.fridai.dev

| # | Exhibit | Demonstrates |
|---|---------|--------------|
| 01 | LLM batch reliability | token-aware batching, integrity checks, staged retries |
| 02 | Bedrock + LangChain structured outputs | cloud LLM integration, Pydantic schemas |
| 03 | Multi-provider model router | fallback chains, schema-validated retries, token ledger |
| 04 | Workflow dispatcher with human gates | staged orchestration, pause semantics |
| 05 | Hybrid RAG on Cloudflare Workers | RRF fusion, graceful degradation |
| 06 | MCP server | tools/resources/prompts, auth, rate limits |
| 07 | Golden-QA eval loop | evals as ship gates |
| 08 | LLM-judge eval report | quality/cost/latency gates |
| 09 | Model pricing analysis | cost engineering |
| 10 | Terraform (GCP) | Infrastructure-as-code |
| 11 | Per-engagement VPS deploy | multi-tenant Docker + Caddy TLS |
| 12 | Docker image leak scanner | supply-chain hygiene for AI IP |
| 13 | Legislation RAG | section-level corpus modelling, hybrid retrieval, verifiable citations (pgvector) |
