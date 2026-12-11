# Learning Log

One entry per task (max 6 lines): key Python/AI concepts used, one design trade-off,
and one likely interview question with a short answer.

## T00 — Scaffold
- Concepts: uv projects (`pyproject.toml` + `uv.lock`, `src/` layout, dependency groups); pytest-asyncio `asyncio_mode=auto`; httpx `ASGITransport` to test FastAPI in-process without a server.
- Tooling: ruff (lint + format, incl. bandit `S` rules), mypy `strict`; Next.js lint via ESLint flat config, Vitest for pure TS logic.
- Trade-off: two separate Postgres containers (app vs analytics) cost a bit more RAM but enforce isolation physically, not just by roles.
- Q: Why commit `uv.lock`/`package-lock.json` and use `uv sync --locked`/`npm ci` in CI? A: Reproducible installs; CI fails if the lockfile drifts from the manifest instead of silently resolving new versions.

## T01 — API base
- Concepts: FastAPI app factory + `lifespan` (dispose engine), pydantic-settings (`SecretStr`, `Literal`/`Field` validation), async SQLAlchemy 2 engine (lazy, `pool_pre_ping`), async Alembic `env.py`, `ContextVar` request id + JSON `logging.Formatter`.
- Testing: `dependency_overrides` swaps the DB probe; `ASGITransport` skips lifespan, so the engine is created lazily in the factory; the real-DB test is marked `integration` and auto-skips.
- Trade-off: asyncpg for the app DB (works on Windows' Proactor loop, fast) vs psycopg 3 everywhere (one driver); psycopg stays for the analytics executor.
- Q: Why validate an incoming `X-Request-ID`? A: It is untrusted input written to logs; a strict regex blocks log injection (newlines, huge values) while still allowing trace propagation.
