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

## T02 — Demo analytics database
- Concepts: seeded `random.Random` + fixed dates + integer cents → reproducible data with a SHA-256 fingerprint; psycopg 3 `COPY ... FROM STDIN` (`write_row`) for fast bulk load; `psycopg.sql.Identifier/Literal` to compose DDL safely.
- Security: least-privilege login role (NOSUPERUSER/NOINHERIT, conn limit), `REVOKE ALL ... FROM PUBLIC` on DB and schema, `GRANT SELECT` on an explicit allow-list; restricted decoy tables prove denial.
- Trade-off: drop-and-recreate in one transaction (simple, always identical, ~5 s) vs incremental migrations for the analytics DB (needed only if the data had to evolve in place).
- Q: Is `default_transaction_read_only = on` enough to stop writes? A: No, any session can `SET` it off; it is defense in depth. Privileges (no INSERT/UPDATE/DELETE/CREATE/TEMP) are the real control, and tests disable read-only mode first to prove it.
