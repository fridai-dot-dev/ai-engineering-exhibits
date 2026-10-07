# AI Engineering Exhibits: Bart Lind

Curated, sanitized excerpts from production and pilot AI systems I have
built or extended: consultation/feedback-analysis pipelines, grounded RAG
chatbots, a personal agent platform ("harness"), and supporting
infrastructure. Full repos are private (client and product IP); each
folder here is a self-contained exhibit with a README covering what it
is, what it demonstrates, and exactly what I authored.

Exhibits 14–15 are the exception and are labelled as such: classical ML
from my 2024 Data Science & AI certification, included so the
foundations under the LLM work are inspectable too. Neither ships real
data — one derives from a corpus of customer call transcripts that will
never be published, the other from copyrighted source PDFs. Both run on
synthetic fixtures generated in-repo.

Exhibit 20 is a second exception. Its original workflows are employer-owned
and contain customer data, so it is rebuilt from the documented design and
runs on synthetic data.

Portfolio hub: https://bart.fridai.dev

| # | Exhibit | Demonstrates |
|---|---------|--------------|
| 01 | LLM batch reliability | token-aware batching, integrity checks, staged retries |
| 02 | Bedrock + LangChain structured outputs | cloud LLM integration, Pydantic schemas, quota-shaped throttling ladder |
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
| 14 | Conversation feature engineering + cluster search | classical NLP, feature engineering, silhouette-driven segmentation |
| 15 | Model selection under a weak signal | model comparison, learning-curve diagnostics, one-standard-error rule |
| 16 | Graceful degradation under failure | semantic fallback ladder, retryability classification, refusing to fabricate |
| 17 | Realtime voice agent | OpenAI Realtime/WebRTC, Gemini Live/WebSockets, streamed PCM audio, interruption, transcription and short-lived session credentials |
| 18 | Consent-gated agent actions | draft-only tools, explicit confirmation, signed authorization, idempotency and durable per-session limits |
| 19 | Private context isolation | hashed bearer exchange, signed sessions, safe projections, expiry and revocation |
| 20 | n8n admissions automation (rebuilt) | event-driven n8n workflows, shared sub-workflow, human approval gates, credential-free pinned runs |
