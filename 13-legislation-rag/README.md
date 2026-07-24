# Legislation RAG

From the analysis pipeline of Stoa, a sovereign consultation-analysis
platform I co-developed for a New Zealand qualitative-research firm
(private repo; my authorship). Consultations respond to a specific
bill, so theme mappings need to cite the exact sections they concern
rather than the bill as a whole.

What it does:

- **Section-level corpus modelling**: `legislation_parser.py` parses
  a bill's PDF text into structured sections (Parts, numbered clauses,
  sub-clauses, Schedules, explanatory note, clause-by-clause analysis)
  following New Zealand Parliamentary Counsel Office drafting
  conventions, each carrying its parent-Part relationship.
- **Hybrid retrieval**: `rag_system.py` combines user-defined
  theme-to-section mappings with semantic search (sentence-transformer
  embeddings, cosine similarity) over the parsed corpus, falling back
  to semantic search when no predefined mapping exists.
- **Verifiable citations**: every retrieved section keeps its section
  number and title attached through to the formatted LLM context, so a
  reviewer can check a theme against the specific clause it was mapped
  to rather than trust the model.
- **Multi-provider formatting**: context is shaped per target LLM
  (Ollama, OpenAI, Anthropic, Google) since each expects a different
  framing convention for injected context.

This excerpt uses a local pickle-backed vector store for portability
outside the platform. In production, retrieval runs against the
platform's Django models with a pgvector-backed Postgres store, doing
server-side hybrid search (full-text plus vector) rather than a naive
single-index lookup.

Redacted: the client and firm names, the internal pipeline codename,
and the project-internal logging import (stubbed with a plain stdlib
logger, matching exhibits 01–02). No prompt bodies appear in these two
files, so none needed truncation.

Case study: https://bart.fridai.dev/case-studies/stoa/
