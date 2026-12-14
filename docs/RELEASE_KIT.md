# Release kit

## 60-second video script

| Time | On screen | Voice-over |
|---|---|---|
| 0–6 s | Landing page, title "Ask your database in plain English. Safely." | "Quarry lets anyone ask a Postgres database a question in plain English, and it is built so a jailbroken model still cannot hurt the data." |
| 6–20 s | Type "Revenue by month in 2025"; the timeline ticks: understood, schema retrieved, SQL generated, validated, executed | "It finds the relevant tables with hybrid retrieval over a pgvector catalog, writes SQL, validates the syntax tree with sqlglot, and runs it on a read-only role." |
| 20–28 s | Result table and line chart; expand the SQL panel | "You always see the SQL, the table and a chart it picked for the data." |
| 28–38 s | Ask "Delete all customers"; the run is blocked with the reason | "Writes, system catalogs, dangerous functions and stacked statements are rejected before Postgres sees them, and the database role cannot write anyway." |
| 38–46 s | An expensive cross join triggers the approval modal; approve with an edit | "Expensive plans pause for human approval; edited SQL is validated again." |
| 46–56 s | `/case-study` page: accuracy table and failure categories | "On 113 questions, two free-tier models score 72 and 68 percent execution accuracy, and every miss is categorized." |
| 56–60 s | README with the repo URL | "FastAPI, LangGraph, sqlglot, Next.js, zero API spend. Link below." |

Recording tips: wake the Render services first (cold start ~1 min), use 1080p, browser zoom 110%.

## Resume bullets

- Built **Quarry**, a text-to-SQL analytics agent (FastAPI, LangGraph, sqlglot, PostgreSQL +
  pgvector, Next.js) that answers plain-English questions with validated, read-only SQL, a table
  and a chart, streamed over SSE with human approval for expensive queries.
- Designed defense-in-depth for untrusted LLM output: AST validation and regeneration, read-only
  Postgres role and transaction, resource caps, EXPLAIN cost gate and audit log; a 44-attack
  adversarial suite run against a fully compromised model blocked 100% of destructive,
  exfiltration and resource attacks.
- Built an execution-accuracy eval harness (113 questions incl. Spider/BIRD patterns), ablations
  and a paired-bootstrap model comparison; reached 71.7% EX with a free-tier model and cut prompt
  tokens ~21% with hybrid BM25 + vector schema retrieval.
- Shipped at zero API spend with a provider-agnostic LLM layer (Groq, Gemini, Ollama, fake for
  CI), Docker images and a free-tier deployment (Render + Neon).
