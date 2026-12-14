# ADR 0004: pgvector in the app DB for schema retrieval

- Status: accepted (T03, T07)
- Date: 2026

## Context

Sending the whole schema to the model costs tokens and adds distractors; real databases have
hundreds of tables. The agent needs the few tables and columns relevant to a question, with
foreign keys to join them.

Options considered: full schema in every prompt, a separate vector DB (Chroma, Qdrant, Pinecone),
pgvector in the app DB.

## Decision

Store a schema catalog (tables, columns, FKs, sample values, embeddings) in the app DB with
pgvector. Retrieval is hybrid: BM25 over catalog text plus vector similarity, fused, then
expanded along foreign keys so joins are possible. Refresh is idempotent and re-embeds only
changed documents.

## Consequences

- One database engine to run and back up; the catalog lives next to users, conversations and the
  audit log, and works on free managed Postgres (Neon supports pgvector).
- The catalog is small (dozens to thousands of rows), well within pgvector's sweet spot; a
  dedicated vector DB would add a service for no measurable gain.
- Measured (T21/T22): retrieval saved ~21–27% of tokens versus the full schema at similar
  accuracy on the 7-table demo DB; with the hash embedder only BM25 ranks, so synonym questions
  ("department" → `categories`) miss. Real embeddings (Ollama `nomic-embed-text`) close that gap.
- Embedding dimension is fixed by the migration (768); changing models means a migration.
