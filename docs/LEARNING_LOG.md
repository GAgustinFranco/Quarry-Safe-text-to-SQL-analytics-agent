# Learning Log

One entry per task (max 6 lines): key Python/AI concepts used, one design trade-off,
and one likely interview question with a short answer.

## T00 — Scaffold
- Concepts: uv projects (`pyproject.toml` + `uv.lock`, `src/` layout, dependency groups); pytest-asyncio `asyncio_mode=auto`; httpx `ASGITransport` to test FastAPI in-process without a server.
- Tooling: ruff (lint + format, incl. bandit `S` rules), mypy `strict`; Next.js lint via ESLint flat config, Vitest for pure TS logic.
- Trade-off: two separate Postgres containers (app vs analytics) cost a bit more RAM but enforce isolation physically, not just by roles.
- Q: Why commit `uv.lock`/`package-lock.json` and use `uv sync --locked`/`npm ci` in CI? A: Reproducible installs; CI fails if the lockfile drifts from the manifest instead of silently resolving new versions.
