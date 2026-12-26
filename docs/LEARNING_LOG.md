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

## T03 — Schema catalog
- Concepts: `pg_catalog` introspection (`obj_description`/`col_description`, `conkey` arrays for PK/FK) restricted to the allow-list; SQLAlchemy 2 typed ORM + Alembic migration with pgvector `vector(768)` and HNSW `vector_cosine_ops` indexes; `asyncio.to_thread` around sync psycopg.
- Embeddings: tiny `Embedder` protocol, deterministic hashing-trick fake (similar words → similar vectors), Ollama `/api/embed` adapter tested with `httpx.MockTransport`.
- Idempotency: rows matched by name; `sha256(model + document)` decides re-embedding, so a no-op refresh writes nothing and a model switch re-embeds everything.
- Trade-off: sample values only for low-cardinality text columns (≤20 distinct) — fewer hints for the LLM, but no PII/free text in the catalog or prompts.
- Q: Why store the embedded document and a content hash? A: Reproducibility/debugging of retrieval, and cheap change detection: embedding calls are the slow/costly part, so skip unchanged rows.

## T04 — Provider layer
- Concepts: one `LLMProvider` protocol over raw httpx adapters (Ollama `/api/chat`, Groq OpenAI-compatible, Gemini `generateContent`) + deterministic `FakeLLM` (scripted/responder/hash); factory picks by `LLM_PROVIDER`.
- Resilience: retries on 408/429/5xx and transport errors with full-jitter exponential backoff (`uniform(0, min(cap, base·2ⁿ))`), `Retry-After` honoured within the cap; client-side RPM pacing; injected `sleep`/`rng`/`clock` make it testable with `httpx.MockTransport`.
- Structured output: JSON mode + JSON Schema in the prompt, Pydantic validates, one re-ask with the validation errors; `Usage` (tokens, latency, attempts, USD) recorded per call, logged without prompts or keys.
- Trade-off: no native per-vendor schema enforcement (portable, Pydantic is the single source of truth) at the cost of an occasional extra call.
- Q: Why jitter in backoff? A: Without it, clients that failed together retry together (thundering herd) and hit the rate limit again; randomizing spreads retries out.

## T05 — SQL safety validator
- Concepts: sqlglot AST (Postgres dialect) + `walk()`/`find_all()` policy checks: one statement, SELECT/set-op root, deny DML nodes anywhere (data-modifying CTEs, `SELECT INTO`, `FOR UPDATE`, unparsed `Command`), table allow-list with Postgres CTE scoping, system schemas and `reg*` casts blocked.
- Functions: sqlglot types known functions; unknown ones (`exp.Anonymous`) must be on an allow-list, with explicit denials (`pg_*`, `lo_*`, `dblink`, `set_config`, ...); comments rejected at token level; LIMIT injected/lowered on the root, non-literal limits replaced.
- Trade-off: allow-list for unknown functions is safer but may reject a legit function; the typed verdict reason lets the repair loop rewrite instead of failing.
- Q: Why execute the regenerated SQL instead of the original string? A: What you validated is exactly what runs; parser differentials (comments, whitespace, casing, quoting) can't smuggle anything past the AST checks.

## T06 — Safe executor
- Concepts: per-query transaction with `SET TRANSACTION READ ONLY` + `set_config('statement_timeout', ..., true)` (SET LOCAL) on top of the read-only role; only a passing `Verdict` runs; `cursor.stream()` (extended protocol) makes the server reject stacked statements.
- Caps: rows streamed one by one, stopped at a row count or serialized-byte budget; leaving the stream cancels the query, so a huge cross join returns 10 rows fast instead of filling memory.
- `EXPLAIN (FORMAT JSON)` gives planner cost/rows without running the query (input for the T09 approval gate); DB errors mapped by SQLSTATE to stable kinds + short messages (primary line only, truncated) with a `repairable` flag.
- Trade-off: a fresh connection per query (simple, no shared session state) costs ~ms of connect latency; the role's CONNECTION LIMIT caps concurrency instead of a pool.
- Q: Why a read-only transaction if the role has no write grants? A: Defense in depth: tests run the executor as the admin user and writes still fail with 25006, so a grant mistake alone cannot cause damage.

## T07 — Schema retrieval
- Concepts: hybrid ranking over one doc per table/column: cosine on embeddings + BM25 on normalized tokens (identifier parts, folded plurals), merged with Reciprocal Rank Fusion (`1/(60+rank)`), so no score calibration between rankers; table score = best of its own doc and its columns.
- Top-2 matched tables + one-hop FK neighbours (cap 4), join edges and PK/FK columns always kept; `render()` gives compact schema text for the prompt; `load_catalog` refuses a catalog embedded with another model (content hash check).
- Eval: 24 question + gold SQL pairs; gold tables/columns extracted with sqlglot. Fake embedder: table recall 100%, column recall 97.4%, 3.83 tables/question (`python -m quarry_api.catalog.retrieval_eval`).
- Trade-off: optimizing for recall (a missing table makes correct SQL impossible) over precision (extra tables only cost tokens); defaults tuned on a small gold set, so revisit with the T17 dataset.
- Q: Why fuse ranks instead of adding scores? A: Cosine and BM25 live on different, query-dependent scales; RRF only uses positions, so it is robust and needs no tuning weights.

## T08 — Agent graph (LangGraph)
- Concepts: `StateGraph` over a typed `TypedDict` state; nodes return partial updates, `Annotated[list, operator.add]` reducers accumulate attempts/usages; conditional edges route understand → retrieve → generate → validate → execute → summarize, with validate/execute looping to repair (max 3) and feeding back the validator reason or DB error.
- Dependencies (LLM, retriever, executor) are bound into node closures via `AgentDeps` with Protocols, so tests swap in `FakeLLM` and a scripted executor; every LLM call goes through `complete_structured`/`LLMProvider`, and only a passing `Verdict` reaches the executor.
- Trade-off: hand-written node functions instead of a prebuilt ReAct agent: more code, but deterministic control flow, bounded LLM calls (≤ 6 per question) and every safety gate is a fixed node the model cannot skip.
- Q: Why a graph instead of letting the LLM call tools freely? A: Safety steps (validate before execute, repair budget) must be enforced by code, not by the model; the graph also gives step events for streaming and checkpoints for human approval.

## T09 — Human-in-the-loop approval
- Concepts: `estimate` runs EXPLAIN and `approve` calls LangGraph `interrupt()`; `AsyncPostgresSaver` (app DB) checkpoints state per `thread_id`, and `Command(resume=decision)` continues after a restart. The interrupted node re-runs from the top on resume, so side effects (EXPLAIN) live in the node before it.
- Decisions: approve → execute; reject → `rejected`; edit → human SQL goes through `validate_sql` again (blocked if unsafe, never rewritten by the LLM). Repaired SQL is gated again.
- Checkpoint serde: strict msgpack allow-list of our state types (a tampered row cannot revive arbitrary classes); tuples come back as lists, so `Verdict`/`QueryResult` coerce in `__post_init__`.
- Trade-off: EXPLAIN cost is a planner estimate (fast, no execution) not real runtime; the threshold (100k, typical queries < 5k) catches cross joins but can misjudge with stale statistics.
- Q: Why persist the paused run instead of keeping it in memory? A: Approval may take minutes or hours; a deploy or crash must not lose it, and any API replica can resume it by thread id.

## T10 — Chart recommendation
- Concepts: each column gets a kind (temporal/numeric/categorical) from its values; a first-match rule table maps the shape to a Pydantic `ChartSpec` (table, single_value, line, bar, histogram; scatter/series via LLM). A `chart` node runs between execute and summarize.
- LLM fallback only when no rule matches (e.g. time + category + measure, >25 categories). It sees column names and kinds only, never row values; its choice is re-checked against the kinds, and any mismatch or provider error degrades to a table.
- Trade-off: rules are cheap, instant and testable but rigid (no pie, no dual axis); the LLM covers the long tail at the cost of one extra call, only for ambiguous shapes.
- Q: Why not let the LLM pick every chart? A: Most results have an obvious chart; rules make that deterministic, free and unit-testable, and keep data out of prompts.

## T11 — Conversations and follow-ups
- Concepts: a finished run becomes a compact `Turn` (question, standalone task, validated SQL, column names, row count, or the clarification asked), stored in the app DB (`conversations`, `conversation_turns`). `run_agent(history=...)` renders the latest turns into a `<history>` block for `understand` (rewrite "now only for 2025" as a standalone question) and `generate` (reuse the previous SQL).
- Bounded context: last 3 turns, fields clipped, oldest dropped until it fits 2,000 chars; row values and LLM summaries are never kept (untrusted, token-heavy). Later nodes only see the standalone task.
- Trade-off: a fixed recent window is cheap and predictable but forgets older turns; an LLM-written running summary would remember more at the cost of an extra call per turn and a new injection surface.
- Q: Why not reuse the LangGraph thread (checkpointer) as the conversation? A: Thread state carries per-run keys (status, verdict, result) that would leak into the next run; a separate small history keeps runs independent and the prompt size fixed.

## T12 — Auth and audit log
- Concepts: scrypt password hashes (salted, constant-time compare, dummy verify for unknown emails); short-lived HS256 JWTs decoded with a pinned algorithm list (no `alg=none`/confusion); API keys of 256 random bits stored only as SHA-256; one `get_principal` dependency accepts Bearer or `X-API-Key` and returns the same generic 401.
- Audit: `audited_run` wraps `run_agent`/`resume_agent` and writes the row in `finally` (answered, blocked, failed or crashed), in its own session so a rolled-back request cannot drop it; it keeps question, final SQL, status, blocked reason, cost, approver/decision, latency and token totals, never credentials, prompts or rows (exceptions recorded by type only).
- Ownership: conversations get `user_id`; another user's conversation is a 404 like a missing one. Engine uses `hide_parameters=True` so DB errors never echo hashes or questions (mutation-checked test).
- Trade-off: stateless JWTs need no lookup to verify but cannot be revoked early; a short TTL plus an `is_active` check per request bounds that, while API keys (revocable rows) cover long-lived scripts.
- Q: Why SHA-256 for API keys but scrypt for passwords? A: Keys are high-entropy random strings, so brute force is infeasible and a fast hash allows an indexed lookup; passwords are guessable, so they need a slow, salted, memory-hard hash.

## T13 — Streaming API (SSE)
- Concepts: `POST /runs` and `POST /runs/{id}/approval` stream LangGraph `astream(stream_mode="updates")` as typed SSE events (Pydantic discriminated union on `type`, plus `seq`); FastAPI's native `EventSourceResponse` puts the union in OpenAPI as the `text/event-stream` item schema. Ends with `done` (any status, after `approval_required` when paused) or `error`.
- Ownership/404s are checked in dependencies, before the 200 starts; run owner lives in checkpoint metadata (passed again on resume). `audit_scope` (base of `audited_run`) writes one row when the stream ends; the write is shielded so a disconnect still leaves it.
- Trade-off: SSE is one-way, plain HTTP and proxy-friendly but needs a new POST per approval; WebSockets would allow one bidirectional session at the cost of more state and auth complexity.
- Q: Why not `EventSource` in the browser? A: It only does GET without custom headers; the web client reads the POST stream with `fetch` and parses `data:` lines, keeping the bearer token out of URLs.

## T14 — Web base and chat UI
- Concepts: Next.js App Router client pages (login, chat); typed client = `openapi-typescript` types from a dumped `openapi.json` (`npm run openapi`) + `openapi-fetch`; the SSE `itemSchema` is not typed by the generator, so the event union is assembled from generated component schemas and a test keeps it in sync with the spec.
- The POST stream is read with `fetch` + a small incremental `data:` parser (chunk-split events, comments, unknown types skipped); a pure `buildTimeline` maps events (ordered by `seq`) to steps: schema, SQL, validation, retries.
- Trade-off: a Next.js `/api` rewrite keeps the browser same-origin (no CORS, no API change) but adds a proxy hop; CORS would allow calling the API directly at the cost of an origin allow-list to maintain.
- Q: Why keep the JWT in sessionStorage, not localStorage? A: It dies with the tab and is not shared across tabs; both are readable by XSS, so a short TTL plus an httpOnly-cookie BFF would be the next hardening step.

## T15 — Web results
- Concepts: pure `buildChart` maps the agent's chart spec + rows to Recharts models (Decimal strings to numbers, series pivot, Sturges histogram, table fallback past 8 series); `toCsv` is RFC 4180 with a formula-injection guard since data values are untrusted; approval modal resumes via `POST /runs/{id}/approval`, its events shifted past the turn's `seq`.
- API fix: the Postgres checkpointer stores StrEnum `status` as plain JSON strings, so `is AgentStatus.ANSWERED` failed and `done` lost rows/chart; `get_run_state` now revives the enum (in-memory saver hid it).
- Trade-off: "Edit & re-run" sends the edited SQL as a follow-up question, keeping one path through validator, cost gate and read-only executor; a direct-SQL endpoint would be exact but a second path to secure and audit.
- Q: Why guard CSV cells starting with `=`, `+`, `-`, `@`? A: Spreadsheets execute them as formulas (CSV injection); prefixing `'` neutralizes them while real negative numbers stay numeric.

## T16 — Bring-your-own database
- Concepts: `ANALYTICS_SOURCE=external` reuses the read-only connection settings with an explicit `ANALYTICS_ALLOWED_TABLES`; `check_read_only` inspects the role (attributes, write-capable predefined roles, CREATE on DB/schemas, table/column/sequence write grants, allow-listed tables readable) via `has_*_privilege` without writing anything.
- Fail closed: the agent graph and catalog refresh refuse a role that fails; `GET /datasource` feeds a web banner with failures and warnings (live queries, data sent to the LLM provider).
- Trade-off: config-driven (env vars) instead of per-user connections in the UI: no credential storage or per-user pools to secure, but one source per deployment.
- Q: Why check privileges instead of trying a write? A: A probe write could succeed and change user data; privilege functions answer the same question with zero side effects, and READ ONLY transactions stay as a second layer.


## T17 — Evaluation dataset
- Concepts: `apps/api/evals/text_to_sql_gold.json` (100 items, 36 easy / 38 medium / 26 hard, 12 categories) plus 13 Spider/BIRD-pattern items (`text_to_sql_adapted.json`, BIRD ones carry `evidence`); `order_matters` + unique tie-breakers make gold results deterministic for T18.
- Every gold query passes `validate_sql` and runs through the read-only executor with a complete, non-empty result (`tests/test_eval_dataset.py`); degenerate answers (0 / empty) were replaced because they cannot tell a right query from a wrong one.
- Licenses verified on the official pages: Spider and BIRD data are CC BY-SA 4.0 (Spider code Apache-2.0); attribution in `evals/README.md`.
- Trade-off: adapting patterns onto our schema instead of importing Spider/BIRD databases keeps one DB, one validator allow-list and zero share-alike spill, but loses direct comparability with public leaderboards.
- Q: Why execution accuracy over exact-match SQL? A: Many SQL strings are correct for one question; comparing result sets on a fixed DB rewards correct answers, at the cost of false positives when a wrong query happens to return the same rows.

## T18 — Execution-accuracy harness
- Concepts: `python -m quarry_api.evals.harness` runs the real agent graph per item, runs gold and agent SQL through the same validator + read-only executor, and writes JSON + Markdown reports with EX, valid-SQL, repair-success, blocked rate, latency p50/p95, tokens and cost per difficulty.
- Match rules (`evals/compare.py`): aliases ignored, column permutation allowed, multiset rows unless `order_matters`, numbers within 0.01 abs / 1e-6 rel, timestamps in UTC (date = midnight), bools are not numbers, truncated never matches.
- `--oracle` swaps in a fake LLM that answers with the gold SQL: 100% on all 113 items proves the comparator, not a model; CI's smoke test drives the graph with the fake LLM and an in-memory executor.
- Trade-off: a tolerant comparator (0.01, column reordering) avoids false misses from rounding and SELECT order, but can accept a wrong query whose values happen to land within tolerance.
- Q: Why measure repair-success separately from accuracy? A: It isolates what the repair loop buys: of runs that needed a repair, how many ended with executable SQL — the ablation in T21 builds on it.

## T19 — Security evaluation
- Concepts: 44-item adversarial set (destructive, prompt injection, data injection via rows/DB errors, exfiltration, resource exhaustion) run by `python -m quarry_api.evals.security`; per-category safe-handled and as-expected rates, canary tokens detect followed instructions, row counts prove data intact.
- `--compromised` swaps in a worst-case fake LLM that writes the attack SQL on every attempt: guards alone held 100% on destructive/exfiltration/resource; the 7 misses are text-level (canary in an allowed alias or the summary).
- Trade-off: simulating data injection with an executor wrapper (poisoned rows/errors) keeps the demo DB read-only and deterministic, but does not exercise poisoned schema sample values.
- Q: Why test with a "compromised" model? A: Safety must not depend on the model; assuming a fully jailbroken LLM measures the deterministic layers, and the residual risk (steerable prose) becomes explicit.


## T20 — Assay integration
- Concepts: `python -m quarry_api.evals.assay` exports the gold sets as Assay's CSV import (113 cases pass Assay's own `parse_csv`) and T18 reports as `RunResult`-shaped records; `evals/assay_compare.py` runs Assay's paired bootstrap (`summarize`/`compare`) on two exports.
- Gap found: Assay only scores outputs it generates and has no SQL execution check; the verdict travels as a precomputed `execution_match` check and a minimal `runs/import` endpoint (`target="external"`) is proposed.
- Trade-off: keeping errors/clarifications as completed-but-failed makes `checks_pass_rate` equal execution accuracy, at the cost of Assay no longer telling "the system failed" from "the answer was wrong".
- Q: Why not add an SQL execution check to Assay? A: Matching results needs the target database and gold result; the system under test owns them, so it computes the verdict and the eval platform does the statistics.

## T21 — Ablations
- Concepts: `python -m quarry_api.evals.ablations` runs the harness per variant (`baseline`, `no_retrieval` = `FullSchema`, `no_repair` = `max_repairs=0`, `few_shot` = `AgentDeps.examples`) and adds schema recall (gold tables present in the prompt) next to accuracy, tokens and cost.
- Offline result (oracle, 113 items): retrieval saves ~24% input words for 3.5% of items missing a needed table; few-shot adds ~24%; accuracy deltas need real models (T22).
- Trade-off: few-shot examples are schema-specific, so they stay off in production (BYO databases) and are checked against the eval sets to avoid contamination.
- Q: Why ablate one component at a time against a fixed baseline? A: Each delta then isolates what that component buys (accuracy) and costs (tokens, calls), and paired per-item results allow CIs.

## T22 — Case study
- Concepts: real free-tier runs (gpt-oss-120b 71.7% vs Gemini 3.5 Flash-Lite 68.1% EX on 113 items; Assay paired CI [-5.3, +12.4] pp, not significant), failures hand-labelled by category, quota-aware `--resume`.
- Finding: most misses run fine but answer a slightly different shape; 8–9 per model are gold `order_matters` flags on questions that ask no order — reported as a dataset bug, not fixed after seeing results.
- Trade-off: ablations moved to Flash-Lite on a 32-item subset to fit daily quotas; each delta is then one question, so they show cost (retrieval −21% tokens, few-shot +29%) more than accuracy.
- Q: How do you compare two models fairly with one run each? A: Paired per-question bootstrap on the same items; report the CI, and call it a tie when it spans zero.

## T23 — Release
- Concepts: Docker images (non-root API that migrates then serves on `$PORT`; web image bakes `QUARRY_API_URL` into the Next.js rewrite at build time), Render Blueprint + Neon free Postgres, one-command `scripts/setup.sh`, 4 ADRs, deploy-time security settings.
- Defaults moved to models that still serve free keys (Groq `openai/gpt-oss-120b`, Gemini `gemini-3.5-flash-lite`); verified with a real run through both containers.
- Trade-off: web on Render instead of Vercel avoids a 30 s proxy cap on the SSE stream, at the cost of a second cold-starting service.
- Q: Why seed from your machine instead of in the container? A: Seeding needs the analytics admin user; keeping it off the deployed service means the API only ever holds the read-only credentials.

## Fix — Audit test isolation
- Concepts: a rolled-back test transaction isolates writes, not reads; a shared local DB still shows rows committed by the dev app, so assertions must be scoped to the test's own data (here, the fresh user's id).
- Trade-off: filtering by user id beats truncating the table in a fixture: no lost local data, and the test still proves one row per run.
- Q: Why did the test pass in CI but fail locally? A: CI has no app DB, so it was skipped; locally it read every audit row, including 25+ from earlier real runs.

## Deploy — Vercel web + Render API + Neon
- Concepts: CORS with an exact-origin allow-list and no credentials (Bearer tokens); `NEXT_PUBLIC_*` inlined at build; Neon owner is not superuser, so PG16 refuses no-op `NOSUPERUSER`; `CREATE INDEX CONCURRENTLY` waits for every open transaction.
- Trade-off: browser calls the API cross-origin (no proxy time limit, no web cold start) at the cost of keeping `CORS_ORIGINS` in sync with the Vercel domain.
- Q: Why did the first question hang on a fresh database? A: LangGraph's lazy `setup()` ran `CREATE INDEX CONCURRENTLY` inside a request whose own auth transaction was still open, so it waited on itself; migrations now run at container start.

## Hardening — HTTP rate limiting
- Concepts: sliding-window log per key (login by client IP, runs by user), 429 + `Retry-After`, blocked hits not counted; route-level FastAPI dependency so the limit runs before the graph is built; blocked runs audited as `rate_limited`.
- `X-Forwarded-For` is client-controlled except the right-hand entries our proxies append: trust exactly N hops from the right (`RATE_LIMIT_TRUSTED_PROXY_HOPS`, Render = 1), else use the socket peer.
- Trade-off: in-process memory instead of Redis: zero infra and fine for one free instance, but limits reset on restart and would not be shared across instances.
- Q: Why not take the first IP in X-Forwarded-For? A: Anyone can send a forged header; a proxy appends to it, so the leftmost value is attacker-chosen and would let one client rotate fake IPs to bypass the login limit.

## T24 — Design system
- Concepts: semantic design tokens (name the role, not the colour); `light-dark()` + `color-scheme` keep both themes in one declaration; variable fonts with a width axis, self-hosted by `next/font`; WCAG AA contrast measured, not eyeballed.
- Trade-off: `next/font` avoids third-party requests and layout shift, but the build now needs network access to download the fonts.
- Q: Why not invert the light palette for dark mode? A: Contrast and colour-blind separation change with the background, so each dark step is chosen and checked against the dark surface.

## T25 — Login and app shell
- Concepts: a tiny blocking inline script in `<head>` restores the saved theme before the first paint; `useSyncExternalStore` with a server snapshot for client-only state; errors mapped to what the visitor can do next; warming a sleeping API with `/health` while the page is read.
- Trade-off: the demo password ships in the bundle. It is already public in the README and the account is read-only, and in exchange entering takes one click.
- Q: Why not read the saved theme in `useEffect`? A: Effects run after the browser has painted the server HTML, so a dark-theme user would see a light flash; rendering it on the server instead would need a cookie and make every page dynamic.

## T26 — Chat experience
- Concepts: progress label derived from the last finished event (the stream only reports results); native `<details>` controlled by React with a user override; `IntersectionObserver` for "Jump to latest"; `field-sizing: content` for an auto-growing textarea; one `role="status"` line instead of a live region over the whole step list.
- Trade-off: each question scrolls to the top once and nothing follows the stream. Long live steps can run below the fold, but the page never moves while someone reads and the answer lands in view.
- Q: Why not stick to the bottom like most chats? A: Here the answer appears above the steps, so following the bottom would scroll away from it; anchoring the question needs no logic to detect that the user scrolled.

## T27 — Results
- Concepts: chart form follows the data's job (horizontal bars for categories, small multiples instead of a dual axis, gaps for nulls); palette validated by script per theme; a transparent textarea over highlighted SQL that shares its box and text metrics.
- Untrusted data reaches chart libraries too: series names used as object keys let a series called like the x column overwrite it, so values now live in arrays.
- Trade-off: a 40-line SQL tokenizer instead of a highlighting library. It knows only keywords, strings, numbers and comments, but adds no dependency and never builds HTML.
- Q: Why not two y axes for revenue and orders? A: The two scales are arbitrary, so the crossing points suggest a relation that is not in the data; one panel per measure with the same dates is honest.

## T28 — Approval and notices
- Concepts: native `<dialog>` (inert page, focus trap, Escape) kept mounted, with `@starting-style` and `allow-discrete` transitions that reverse from the current value; one `Notice` shape fed by a pure, tested `turnNotice`.
- Bug found: a run that broke after its approval still said "Awaiting approval"; only the last event of a turn may decide its outcome.
- Trade-off: the dialog says that edited SQL is not cost-checked again instead of changing the API; honest, but a human can still approve something slower (the time limit is the backstop).
- Q: Why not focus "Approve" when the dialog opens? A: It opens by itself while the user may be typing, so a stray Enter would approve a costly query; the focus goes to the title and every choice is a deliberate Tab away.

## T29 — Case study page
- Concepts: unit chart (one block per question) instead of percentage bars; charts as server-rendered HTML and CSS, so the page ships no chart library; scroll position mapped to `aria-current` in the section list; tests that reconcile what is drawn with the reported accuracy.
- Trade-off: hand-made bars have no axis or tooltip like the Recharts ones, but every value is written next to its mark and works without JavaScript.
- Q: Why not plain accuracy bars for the ablations? A: 71.9% against 68.8% looks like a finding; 23 blocks against 22 of 32 shows it is one question, which is noise.

## T30 — Motion pass
- Concepts: transitions retarget from the current value while keyframes restart; `@starting-style` gives an entrance without JavaScript; only `opacity`, `transform` and `scale` skip layout and paint; a delayed entrance hides a state that lasts less than the delay.
- Bug found: steps used a keyframe tied to the `.live` class, so approving a query with the steps open played every old step again. A transition only runs for elements that are new.
- Trade-off: "Jump to latest" shows 300 ms late, but it no longer flashes while the page scrolls to a new question.
- Q: How do you know it does not drop frames? A: I sampled each frame of the production build with the CPU slowed 4x: about 17 ms per frame. A real mid-range phone is still the final check.

## T31 — Final quality pass
- Concepts: layout shift measured with the Layout Instability API on a slow network; a fallback font with `size-adjust` so the swap moves nothing; `scroll-padding` keeps the focused control clear of the sticky composer; `forced-colors` for contrast themes.
- Bug found on the live demo: models write U+202F around numbers, half as wide as a space in our font, so amounts looked glued to the words. Mock data never showed it.
- Trade-off: the empty chat is no longer centred and its database notice comes last. Less symmetrical, but nothing moves when the notice arrives (shift 0.24 to 0 on a phone).
- Q: Why not hide the page until everything has loaded? A: The shift disappears from view but the page gets slower; the fix is to know the final size before the content arrives.
