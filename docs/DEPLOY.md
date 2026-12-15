# Deploying the public demo (free tiers)

Target: zero spend. The API is a Docker service on **Render** (free web service), the web app is
on **Vercel** (Hobby), and the two Postgres databases are on **Neon** (free plan). The LLM is the
**Groq** free tier. Why this split: [ADR 0005](adr/0005-web-on-vercel-direct-api.md).

```
browser ──loads page──> quarry web (Vercel, Next.js)
   │
   └──direct HTTPS + SSE (CORS)──> quarry-api (Render, FastAPI)
                                     ├─> Neon project "quarry-app"        (app DB, pgvector)
                                     ├─> Neon project "quarry-analytics"  (demo data, read-only role)
                                     └─> Groq API (openai/gpt-oss-120b)
```

## Free-tier terms (checked 2026-12-14; re-check before relying on them)

| Service | Free allowance that matters here | Consequence |
|---|---|---|
| [Render free web services](https://render.com/docs/free) | Spin down after 15 min without traffic, ~1 min cold start; 750 instance-hours per workspace per month; local disk is wiped on restart | The first API request after idle is slow. One service sleeping when idle stays well under 750 h. Nothing is stored on disk. |
| [Neon Free](https://neon.com/docs/introduction/free-plan) | 100 CU-hours per project per month, 1 GB storage per project, compute suspends after 5 min idle; pgvector supported | Two projects (app + analytics) each stay well under 1 GB (demo data is a few MB). |
| [Vercel Hobby](https://vercel.com/docs/plans/hobby) | Free for personal, non-commercial use; over-quota features pause instead of billing | The site is served from the CDN and never sleeps. The browser calls the API directly, so Vercel's ~30 s proxy limit does not apply. |
| [Groq free tier](https://console.groq.com/docs/rate-limits) | Per-model limits; for `openai/gpt-oss-120b` we saw 30 RPM, 1K requests/day, 8K tokens/min, 200K tokens/day (T22) | ≈ 100 demo questions per day (≈ 2K tokens each). Requests beyond that fail with a provider error; no charge. |

The web app does **not** use its `/api` rewrite on Vercel: Vercel caps proxied requests to external
destinations at about 30 s, which an agent run with repairs can exceed. `NEXT_PUBLIC_API_URL` makes
the browser call the API directly instead, and the API allows that origin via `CORS_ORIGINS`.

## Steps

1. **Neon**: create two projects, `quarry-app` and `quarry-analytics`, in AWS `us-east-1` (the
   Blueprint puts the API in Render's `virginia` region, next to them). Copy each **direct**
   (non-pooled) connection's host, database, user and password. Direct connections keep the
   read-only role's settings (`default_transaction_read_only`, `statement_timeout`) per session.
2. **Seed from your machine** (one-off; uses the admin user, which never goes to Render). In a
   shell with the Neon values exported (do not put them in the committed `.env.example`):
   ```bash
   cd apps/api
   export APP_DB_HOST=... APP_DB_PORT=5432 APP_DB_USER=... APP_DB_PASSWORD=... APP_DB_NAME=...
   export ANALYTICS_DB_HOST=... ANALYTICS_DB_PORT=5432 ANALYTICS_DB_NAME=... ANALYTICS_DB_SSLMODE=require
   export ANALYTICS_DB_ADMIN_USER=... ANALYTICS_DB_ADMIN_PASSWORD=...
   export ANALYTICS_DB_READONLY_PASSWORD="$(openssl rand -hex 24)"   # keep it for step 3
   uv run alembic upgrade head
   uv run python -m quarry_api.analytics.seed
   uv run python -m quarry_api.catalog.refresh
   QUARRY_USER_PASSWORD='...' uv run python -m quarry_api.auth.cli demo@quarry.example
   ```
   There is no public sign-up: the demo login is the account created here.
3. **Render**: New → Blueprint → this repository. `render.yaml` creates `quarry-api`. Fill the
   `sync: false` values: `APP_DB_HOST`, `APP_DB_USER`, `APP_DB_PASSWORD`, `APP_DB_NAME`,
   `ANALYTICS_DB_HOST`, `ANALYTICS_DB_NAME`, `ANALYTICS_DB_READONLY_PASSWORD` (from step 2),
   `GROQ_API_KEY`, and `CORS_ORIGINS` (leave it empty until step 5). `JWT_SECRET` is generated
   by Render. On start the container runs `alembic upgrade head` and the LangGraph checkpointer
   migrations (`python -m quarry_api.agent.checkpoint`), then serves on `$PORT`; Render checks
   `/health` (200 when the app DB answers).
4. **Vercel**: Add New → Project → import this repository, **Root Directory** `apps/web`
   (framework Next.js, defaults for build and output). Environment variable for Production:
   `NEXT_PUBLIC_API_URL=https://<quarry-api>.onrender.com` (no trailing slash). Deploy.
5. Back in Render, set `CORS_ORIGINS` to the Vercel production origin, e.g.
   `https://<project>.vercel.app` (exact, no trailing slash; comma-separate several). Saving it
   redeploys the API.
6. Open the Vercel URL, sign in with the demo account and ask "How many customers are there?".
   The first request after idle waits for the API and Neon to wake up (~1 min).

`NEXT_PUBLIC_API_URL` is inlined at **build** time: changing it needs a Vercel redeploy. Vercel
preview deployments have other origins, so the API rejects them unless you add them to
`CORS_ORIGINS`. The Docker image of the web app (`apps/web/Dockerfile`) still works with the
`/api` rewrite and `QUARRY_API_URL`, for local runs or any host without a proxy time limit.

## Deployed and checked (2026-12-15)

Live at https://quarry-safe-text-to-sql-analytics-a.vercel.app (web, Vercel) and https://quarry-api-5k1z.onrender.com (API, Render), with both
databases on Neon `us-east-1`. Checked: `/health` 200; CORS preflight allows only the Vercel origin;
login, `/datasource` and `/conversations` called directly from the browser; "How many customers are
there?" streamed every step and answered 5,000 (validated SQL, EXPLAIN cost gate, read-only
execution, chart). A cold API took ~53 s to answer `/health`.

## Checked locally (T23)

Both images were built and run against the local Docker DBs: `/health` 200, login through the web
container's `/api` rewrite, and a full SSE run with Groq `openai/gpt-oss-120b` (default model, no
override) answered with validated SQL and 5,000 rows counted. Not checked: Neon and Render
themselves (needs the owner's accounts), and SSE through Render's proxy.

Neon's owner role is not a superuser, and PostgreSQL 16+ refuses even a no-op `NOSUPERUSER`,
`NOREPLICATION` or `NOBYPASSRLS` from such a role ("permission denied to alter role"). The seed
therefore reads the read-only role's flags from `pg_roles` and emits `NO...` only for those it
holds: a fresh role gets just `NOINHERIT`; a role that somehow held `SUPERUSER` makes the seed fail
instead of being left privileged.

Checkpointer migrations run before the server starts, not on the first question: they use
`CREATE INDEX CONCURRENTLY`, which waits for every open transaction, including the asking
request's own auth transaction. On a fresh Neon database the first question hung forever until
this was moved to start-up. If an earlier attempt was interrupted, drop any leftover invalid
index (`SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid`) and restart.

## Operating the demo

- Abuse limits: the API answers 429 with `Retry-After` past 10 logins per IP per 5 min and 20
  runs per user per 10 min (`RATE_LIMIT_*`, `docs/SECURITY.md`); in memory, so a restart resets
  them. Keep `RATE_LIMIT_TRUSTED_PROXY_HOPS=1` on Render, or every visitor shares the proxy's IP.
  The Groq daily quota is still the overall ceiling and costs nothing when hit. Share the demo
  login on request rather than publicly if quota runs out.
- Rotate the demo password with a new user and delete the old one in the app DB; rotate
  `JWT_SECRET` in Render to invalidate all tokens.
- Never set `LLM_INPUT_COST_PER_MTOK`/paid models or a paid provider plan on the demo.
