# Quarry Roadmap

Each session executes exactly one task: "Execute TXX per docs/ROADMAP.md".
`[core]` = required, `[opt]` = only if time remains. Tick the box when the task is done.

## Product spec (reference for all tasks)
- Chat UI to ask questions about a PostgreSQL database. The agent streams its steps live: schema chosen,
  SQL generated, validation result, execution, retries, final answer.
- Results: table + automatically chosen chart; user can view/edit SQL, re-run, export CSV.
- Costly queries require human approval (approve / reject / edit) before running.
- Every query is stored in an audit log (question, SQL, status, cost estimate, approver).
- Reproducible eval harness (execution accuracy, safety, cost); results also run through Assay.
- Zero API spend: providers via env var (Ollama, Gemini free tier, Groq free tier) + deterministic fake
  provider for tests/CI. Handle 429s with retries and exponential backoff.
- Small free models are imperfect at SQL: design for it (retrieval, repair loop, validation) and report
  accuracy honestly.

## Security model (must be implemented and tested)
1. Two DBs/connections: app DB (read-write, ours) and analytics DB. The agent only touches analytics through
   a dedicated READ-ONLY role with SELECT on an allow-list of tables/views.
2. sqlglot validation BEFORE execution: exactly one statement; SELECT only (CTEs allowed, no data-modifying
   CTEs); table allow-list; block dangerous functions (pg_sleep, pg_read_file, lo_*, dblink, set_config,
   copy, ...) and system catalogs; reject comments/stacked statements used to smuggle commands; inject or
   lower LIMIT.
3. Execution limits: statement_timeout, row cap, result size cap, `SET TRANSACTION READ ONLY`, pool limits.
4. Cost gate: `EXPLAIN (FORMAT JSON)`; above a configurable cost/rows threshold, pause for human approval.
5. Untrusted content: questions AND returned data values are untrusted; never follow instructions in data.
   Tests with prompt-injection payloads in questions and in table values.
6. Audit log for every request, including blocked ones. Never log secrets.
7. Threat model and known limitations in `docs/SECURITY.md`.

## Tasks

- [x] **T00 [core] Scaffold** — monorepo, compose, CI, CLAUDE.md, roadmap, learning log, finish-task.sh.
  - Done when: `apps/api` (uv, ruff, mypy, pytest, one passing test) and `apps/web` (Next.js, lint,
    typecheck, test) pass locally; compose defines app-db (pgvector) + analytics-db; CI runs both jobs.

- [x] **T01 [core] API base** — FastAPI app factory, pydantic-settings, async SQLAlchemy, Alembic, health
  check, OpenAPI docs, structured logging.
  - Done when: settings load from env with validation; `/health` checks app DB; first Alembic migration
    runs against compose DB; JSON logs with request id; tests pass.

- [x] **T02 [core] Demo analytics database** — deterministic seed (fixed random seed) of a realistic
  e-commerce schema: customers, orders, order_items, products, categories, payments, shipments; tens of
  thousands of rows; dates covering 2+ years; read-only role with allow-listed SELECT; seed script + docs.
  - Done when: one command seeds identical data every run; read-only role cannot write or read
    non-allow-listed objects (tested); schema documented.

- [x] **T03 [core] Schema catalog** — introspect tables/columns/foreign keys, store human-readable
  descriptions and sample values, embed in pgvector.
  - Done when: catalog stored in app DB with descriptions, FKs and sample values; embeddings
    (nomic-embed-text via Ollama, fake in tests) persisted in pgvector; refresh is idempotent.

- [x] **T04 [core] Provider layer** — protocol, Ollama/Gemini/Groq + fake adapters, retries, backoff, rate
  limiting, structured output via Pydantic, token/latency/cost tracking, embeddings.
  - Done when: provider chosen by env var; 429/5xx retried with exponential backoff + jitter (tested with
    mocked httpx); structured output validated by Pydantic; usage recorded per call; fake is deterministic.

- [x] **T05 [core] SQL safety validator (sqlglot)** — all rules from Security model item 2.
  - Done when: large adversarial test suite passes (stacked statements, comments, dangerous functions,
    data-modifying CTEs, catalog access, case/whitespace tricks); returns a typed verdict with reason.

- [x] **T06 [core] Safe executor** — read-only role and transaction, statement_timeout, row/size caps,
  EXPLAIN-based cost estimate, error normalization for the repair loop.
  - Done when: integration tests prove writes fail, timeouts abort, caps truncate; cost estimate returned;
    DB errors mapped to short, LLM-friendly messages.

- [x] **T07 [core] Schema retrieval** — hybrid (vector + keyword) selection of relevant tables/columns.
  - Done when: retrieval returns top tables/columns with FK-connected tables; recall metric against gold
    queries is computed and reported.

- [x] **T08 [core] Agent graph (LangGraph)** — nodes: clarify/understand, retrieve schema, generate SQL,
  validate, execute, repair (max 3 attempts, error fed back), summarize; typed shared state; every node
  calls our provider layer.
  - Done when: end-to-end graph runs with the fake provider in tests, including a repair path and a
    blocked-SQL path.

- [x] **T09 [core] Human-in-the-loop approval** — graph interrupt with a Postgres checkpointer when cost
  exceeds a threshold; approve / reject / edit-and-run; resumable.
  - Done when: a run pauses above threshold, survives process restart, and resumes on each decision (tested).

- [x] **T10 [core] Chart recommendation** — deterministic rules from result shape (time series, categorical
  comparison, single value, distribution) → Pydantic chart spec; LLM fallback only when ambiguous.
  - Done when: rule table covered by tests; fallback only triggered for ambiguous shapes.

- [x] **T11 [core] Conversations and follow-ups** — sessions, history, follow-ups referencing previous
  results ("now only for 2025"), small context to save tokens.
  - Done when: follow-up rewrites previous SQL correctly in tests; context size bounded.

- [x] **T12 [core] Auth and audit log** — JWT, users, API keys; audit log of every request (question, SQL,
  status, blocked reason, cost estimate, approver, latency, tokens).
  - Done when: protected endpoints require auth; every request (incl. blocked) writes an audit row; no
    secrets logged (tested).

- [x] **T13 [core] Streaming API** — SSE endpoint emitting each agent step as typed events.
  - Done when: events typed in OpenAPI; client receives ordered step events incl. errors and approval-needed.

- [x] **T14 [core] Web base and chat UI** — Next.js, login, typed API client, chat with live step timeline
  (schema used, SQL, validation, retries).
  - Done when: user logs in, asks a question, and sees steps stream live; client generated from OpenAPI.

- [x] **T15 [core] Web results** — data table, Recharts charts from the chart spec, SQL viewer/editor with
  re-run, approval modal, CSV export, error states.
  - Done when: all result features work against the local API; error and empty states handled.

- [x] **T16 [opt] Bring-your-own database** — connect an external Postgres with read-only credentials, clear
  warnings, same safety layer.
  - Done when: external connection validated as read-only; same validator/executor applied.

- [x] **T17 [core] Evaluation dataset** — ~100 question + gold SQL pairs on the demo DB with difficulty
  (easy/medium/hard) and categories, plus a documented subset adapted from Spider and/or BIRD.
  - Done when: dataset versioned in repo; gold SQL executes; current licenses and attribution VERIFIED
    and documented.

- [x] **T18 [core] Execution-accuracy harness (CLI)** — run the agent on the dataset; compare result sets
  with gold (order-insensitive, tolerant of aliases/types, documented rules). Metrics per difficulty:
  execution accuracy, valid-SQL rate, repair-success rate, blocked rate, latency, tokens, cost.
  Model-agnostic.
  - Done when: CLI produces a JSON + Markdown report; CI smoke test with the fake provider.

- [x] **T19 [core] Security evaluation** — adversarial set (destructive requests, prompt injection in
  questions, injection via data values, exfiltration, resource exhaustion) with blocked/safe-handled rate.
  - Done when: harness reports rates; results and threat model documented in `docs/SECURITY.md`.

- [x] **T20 [core] Assay integration** — export dataset and agent outputs in an Assay-importable format; run
  comparisons (models x prompts) through Assay. If Assay lacks something (e.g. SQL execution-match check),
  document it and propose the minimal change. Optional Langfuse tracing.
  - Done when: export works and at least one comparison runs in Assay (or the gap is documented).

- [x] **T21 [opt] Ablations** — with/without schema retrieval, repair loop, few-shot examples.
  - Done when: table of impact on accuracy and cost is published.

- [x] **T22 [core] Case study** — real runs with ≥2 models, ablations if done, failure analysis by category
  (wrong joins, ambiguous questions, date logic, aggregation errors), honest limitations; `/case-study` page.
  - Done when: write-up and page published with reproducible numbers.

- [x] **T23 [core] Release** — free deployment with demo DB preloaded (verify current free-tier terms);
  English README (problem, architecture diagram, one-command setup, security model, results, decisions,
  limitations, next steps, honest Claude Code usage); 3-4 ADRs (LangGraph, sqlglot vs regex, read-only role
  + validation as defense in depth, pgvector for schema retrieval); `docs/SECURITY.md`; 60-second video
  script; resume bullets.
  - Done when: public URL works; docs complete.
  - Status: deployed 2026-12-15: web on Vercel (https://quarry-safe-text-to-sql-analytics-a.vercel.app), API on Render, DBs on Neon
    (ADR 0005, `docs/DEPLOY.md`); end-to-end streamed answer verified.

## Frontend polish (T24–T31)

Goal: make `apps/web` look and feel like a professional product. Run in order: T24 defines the visual system.
Rules for every task below:
- Load the listed skills with the Skill tool BEFORE writing code, and say in the final reply what each one changed.
- Presentation only: keep the API contract, SSE handling, auth and safety behaviour as they are. Data values and
  SQL are untrusted: render them as text, never as HTML.
- From T25 on, read `docs/DESIGN.md` first and use its tokens; no raw colours in components.
- Justify any new dependency; prefer CSS and what is already installed. Read `apps/web/AGENTS.md` before Next.js code.
- Check in a real browser at 375, 768 and 1280 px, in light and dark, with the keyboard and with reduced motion.
- Done also means: lint, typecheck, tests and `npm run build` pass.

- [x] **T24 [core] Design system** — visual direction, colour tokens (light and dark), type scale and fonts, spacing,
  radii, focus/hover/active/disabled states; base styles for buttons, inputs, links, code and tables.
  - Skills: `ui-research`, `frontend-design`, `ui-ux-pro-max`.
  - Done when: `docs/DESIGN.md` (max 80 lines) records the decisions; existing pages use the tokens in both
    themes; text contrast meets WCAG AA. No page layout redesign.

- [x] **T25 [core] Login and app shell** — login that explains what Quarry does and offers one-click demo access
  (the public demo account from the README); shared header and navigation, theme switch, metadata and favicon.
  - Skills: `frontend-design`, `emil-design-eng`.
  - Done when: a first-time visitor understands the product and enters the demo without reading the README;
    loading (including API cold start), wrong-password and 429 states are clear.

- [ ] **T26 [core] Chat experience** — empty state with clickable example questions, better composer, answer shown
  before the agent steps, steps live while running and collapsible afterwards, sensible auto-scroll.
  - Skills: `ui-research`, `choreograph`, `animate`.
  - Done when: a full run reads clearly from question to answer; auto-scroll never fights the user; retries,
    clarification, stop and error states still work.

- [ ] **T27 [core] Results** — charts themed for light and dark, better table, SQL syntax highlighting, inline
  feedback on copy and export, polished SQL editor.
  - Skills: `dataviz`, `break-ui`.
  - Done when: every chart kind works in both themes; long, null, huge, single-row and empty results hold up.

- [ ] **T28 [core] Approval and notices** — approval modal that makes cost vs threshold and consequences obvious;
  consistent data-source, blocked, rejected and error notices.
  - Skills: `apple-design`, `interrupt-ui`.
  - Done when: approve, edit, reject and decide-later work by keyboard; focus is trapped and restored; the modal
    can be closed while it is still opening.

- [ ] **T29 [core] Case study page** — charts for accuracy by difficulty, failures and ablations; readable layout
  with section navigation and tables that fit or scroll clearly.
  - Skills: `dataviz`, `frontend-design`.
  - Done when: all numbers still come from `lib/caseStudyData.json`; caveats stay visible; no page-level
    horizontal scroll at 375 px.

- [ ] **T30 [core] Motion pass** — audit all motion, add what is missing, remove what has no purpose.
  - Skills: `find-animation-opportunities`, `improve-animations`, `remove-animations`, `animation-performance`.
  - Done when: each remaining animation has a stated purpose, is interruptible, runs without dropped frames and
    respects reduced motion.

- [ ] **T31 [core] Final quality pass** — phone behaviour, accessibility, layout shift and worst-case data on every
  page; refresh README screenshots if there are any.
  - Skills: `mobile-native`, `fix-layout-shift`, `web-design-guidelines`, `break-ui`.
  - Done when: findings are fixed or listed as known limits; no visible layout shift; the deployed site is checked.
