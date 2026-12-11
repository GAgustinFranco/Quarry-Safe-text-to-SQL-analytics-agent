# Quarry API

FastAPI backend for Quarry. See the root README and `docs/ROADMAP.md`.

```bash
uv sync
uv run alembic upgrade head   # app DB must be up: docker compose up -d app-db
uv run python -m quarry_api.analytics.seed   # analytics DB: docker compose up -d analytics-db
uv run python -m quarry_api.catalog.refresh   # schema catalog + embeddings (idempotent)
uv run uvicorn quarry_api.main:create_app --factory --reload
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```
