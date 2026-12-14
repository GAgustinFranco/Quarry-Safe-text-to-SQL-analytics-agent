#!/usr/bin/env bash
# One-command local setup: DBs up, API deps, migrations, demo data, schema catalog, web deps.
# Idempotent (the seed recreates identical data). Usage: ./scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || cp .env.example .env
docker compose up -d --wait

cd apps/api
uv sync
uv run alembic upgrade head
uv run python -m quarry_api.analytics.seed
uv run python -m quarry_api.catalog.refresh

cd ../web
npm ci

cat <<'EOF'

Setup done. Next:
  cd apps/api && uv run python -m quarry_api.auth.cli you@example.com   # create a login
  cd apps/api && uv run python -m quarry_api.serve                      # API on :8000
  cd apps/web && npm run dev                                            # web on :3000
LLM_PROVIDER=fake works offline; set LLM_PROVIDER=groq + GROQ_API_KEY in .env for a real model.
EOF
