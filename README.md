# Quarry

**Ask your database in plain English. Safely.**

Quarry is a text-to-SQL analytics agent. Ask a business question in natural language; it finds the
relevant schema, writes SQL, validates it, runs it read-only on PostgreSQL, repairs it on failure
and returns a table, a chart and a short summary, streaming each step to the UI.

- **Live demo**: [quarry-safe-text-to-sql-analytics-a.vercel.app](https://quarry-safe-text-to-sql-analytics-a.vercel.app). Demo login: `demo@quarry.example` /
  `demoquarry2026!` (shared account, read-only demo data). The API runs on a free tier that sleeps
  when idle, so the first request takes ~1 min; the free LLM quota may run out on busy days.
- **Results**: [docs/CASE_STUDY.md](docs/CASE_STUDY.md) and the app's `/case-study` page.
- **Security model**: [docs/SECURITY.md](docs/SECURITY.md).

## The problem

Business users wait on analysts for simple questions, and "chat with your database" demos send
model-written SQL straight to a production connection. An LLM can be confused, or jailbroken by
the question or by text stored in the data. Quarry is built on the assumption that **the model is
fully compromised**: no safety property depends on it behaving.

## Architecture

```mermaid
flowchart LR
  UI["Next.js web<br/>chat, timeline, table, chart"] -- "SSE via /api rewrite" --> API["FastAPI<br/>auth, runs, audit"]
  API --> G
  subgraph G["LangGraph agent"]
    direction LR
    U[understand] --> R[retrieve schema] --> Gen[generate SQL] --> V[validate<br/>sqlglot AST]
    V --> E[EXPLAIN cost] --> A{approval?} --> X[execute<br/>read-only]
    X -- error --> Rep[repair ≤3] --> V
    X --> C[chart] --> S[summarize]
  end
  R -. "BM25 + pgvector" .-> AppDB[("App DB<br/>Postgres + pgvector<br/>users, catalog, checkpoints, audit")]
  X -- "read-only role" --> AnDB[("Analytics DB<br/>demo e-commerce or BYO")]
  G -- "provider layer" --> LLM["Groq / Gemini / Ollama / fake"]
```

- `apps/api` — Python 3.12, FastAPI, LangGraph, sqlglot, SQLAlchemy (app DB), psycopg 3 (analytics DB).
- `apps/web` — Next.js App Router, React, Recharts, OpenAPI-generated client.
- Two databases by design: the app DB (ours, read-write) and the analytics DB (the data, reached
  only with a read-only role).

## Setup (one command)

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node 24.

```bash
./scripts/setup.sh
```

It copies `.env.example` to `.env`, starts both DBs, installs dependencies, migrates, seeds the
demo data and builds the schema catalog. Then create a login and start both apps:

```bash
cd apps/api && uv run python -m quarry_api.auth.cli you@example.com
cd apps/api && uv run python -m quarry_api.serve      # http://localhost:8000
cd apps/web && npm run dev                            # http://localhost:3000
```

`LLM_PROVIDER=fake` runs offline (tests and CI). For real answers set `LLM_PROVIDER=groq` and a free
`GROQ_API_KEY` in `.env` (default model `openai/gpt-oss-120b`), or `gemini` with
`gemini-3.5-flash-lite`. To query your own Postgres, see [docs/ANALYTICS_DB.md](docs/ANALYTICS_DB.md).

Checks: `cd apps/api && uv run ruff check . && uv run mypy && uv run pytest` and
`cd apps/web && npm run lint && npm run typecheck && npm test`.

## Security model

Layers, each assuming the one before it failed (details and threat model in
[docs/SECURITY.md](docs/SECURITY.md)):

1. Prompts treat the question, data values and DB errors as untrusted data.
2. **sqlglot AST validation**: one statement, SELECT/CTE only, no writes anywhere, table
   allow-list, no system catalogs, function allow-list, no comments; the SQL that runs is
   regenerated from the AST with an enforced LIMIT.
3. **Read-only Postgres role** with SELECT on allow-listed tables, in a READ ONLY transaction.
4. Statement timeout, row and byte caps, small pool.
5. **EXPLAIN cost gate** with human approval; edited SQL is validated again.
6. Audit log of every run, including blocked ones.

A 44-attack adversarial suite run against a deliberately compromised model blocked 100% of
destructive, exfiltration and resource-exhaustion attacks; the residual risk is steerable prose in
summaries, which is always shown next to the real SQL and table.

## Results

113 questions with gold SQL on the demo DB (100 original + 13 Spider/BIRD patterns), execution
accuracy, real free-tier runs on 2026-12-13 ([full case study](docs/CASE_STUDY.md)):

| Model | Exec. accuracy | Easy / Medium / Hard | Valid SQL | Tokens / question |
|---|---:|---:|---:|---:|
| Groq `openai/gpt-oss-120b` | **71.7%** | 86.8 / 70.5 / 54.8% | 94.7% | 2071 |
| Gemini `gemini-3.5-flash-lite` | **68.1%** | 97.4 / 56.8 / 48.4% | 99.1% | 1501 |

The difference is not significant (paired bootstrap, +3.5 pp, 95% CI [-5.3, +12.4]). Most misses
are valid SQL answering a slightly different shape; 8–9 per model are a dataset bug (gold fixes
an order the question does not ask for). Ablations on 32 questions: each change (retrieval off,
repair off, few-shot on) moved exactly one question, so they mainly show cost: the full schema
costs 27% more tokens and few-shot 29% more.

## Decisions

- [ADR 0001 — LangGraph for the agent loop, with our own provider layer](docs/adr/0001-langgraph-for-the-agent.md)
- [ADR 0002 — sqlglot AST validation instead of regex](docs/adr/0002-sqlglot-ast-validation-not-regex.md)
- [ADR 0003 — Read-only role and validation as defense in depth](docs/adr/0003-read-only-role-plus-validation.md)
- [ADR 0004 — pgvector in the app DB for schema retrieval](docs/adr/0004-pgvector-for-schema-retrieval.md)
- [ADR 0005 — Web on Vercel, browser calls the API directly](docs/adr/0005-web-on-vercel-direct-api.md)

## Limitations

- One synthetic schema and author-written questions; not comparable with Spider/BIRD leaderboards.
- One run per model (free-tier quotas); the hash embedder means only BM25 ranks tables in the
  measured runs.
- No column-level policy (allow-listed tables are fully readable) and no HTTP rate limiting yet.
- Free-tier hosting: cold starts, and the Groq daily quota caps demo traffic.

## Next steps

- Fix the dataset's unrequested `order_matters` flags and re-run both models.
- Real embeddings in the measured runs; column-level grants; per-user rate limits.
- Eval repetitions to put confidence intervals on ablations.

## How this was built (Claude Code usage)

Quarry was built with Claude Code as a pair programmer, one roadmap task per session
([docs/ROADMAP.md](docs/ROADMAP.md), T00–T23). I wrote the spec, task list and acceptance criteria,
reviewed every diff and did all git work by hand; Claude Code wrote most of the code, tests and
first drafts of the docs within those constraints (`CLAUDE.md`). Each task ended with lint,
type-check and tests passing and a [learning-log](docs/LEARNING_LOG.md) entry I used to make sure
I could explain the concepts and trade-offs myself. The LLM inside Quarry uses free-tier
Groq/Gemini models only; no Claude or paid API is called at runtime.

## License

No license file yet; all rights reserved until one is added.
