# Quarry API

FastAPI backend for Quarry. See the root README and `docs/ROADMAP.md`.

```bash
uv sync
uv run uvicorn quarry_api.main:app --reload
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```
