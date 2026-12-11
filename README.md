# Quarry

**Ask your database in plain English. Safely.**

Quarry is a text-to-SQL analytics agent: ask a business question in natural language and it finds
the relevant schema, generates SQL, validates it, executes it safely against PostgreSQL (read-only),
self-corrects on failure, and returns a table plus a chart.

> Work in progress. See [docs/ROADMAP.md](docs/ROADMAP.md) for the plan and status.

## Quick start (dev)

```bash
cp .env.example .env
docker compose up -d                       # app DB (pgvector) + analytics DB
cd apps/api && uv sync && uv run pytest    # API
cd apps/web && npm ci && npm run dev       # Web
```
