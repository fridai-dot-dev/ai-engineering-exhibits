# Hybrid RAG Retrieval on Cloudflare Workers

From my productized website→demo pipeline: keyword (MiniSearch) and
vector (768-dim Gemini embeddings, L2-normalized cosine via dot
product) retrieval fused by Reciprocal Rank Fusion. Self-guarding: if
the vector store is missing or stale (corpus-hash check), it silently
degrades to keyword-only rather than failing. Runs inside a Pages
Function with SSE streaming and a multi-provider fallback chain.
Two live deployments pass golden-QA suites against this code.
