# Case study: real free-tier models on the Quarry agent (T22)

How often does Quarry answer a plain-English question correctly, how does it fail, and what do
its components buy? Two real models, the full production pipeline and every miss reviewed by hand.
The same numbers are rendered by the web app's `/case-study` page.

## Setup

- **Questions**: 113 with gold SQL on the seeded demo e-commerce DB (`SEED = 42`, "today" =
  2025-12-31): 100 original (36 easy / 38 medium / 26 hard) and 13 adapted from Spider and BIRD
  question patterns. Dataset rules: `apps/api/evals/README.md`.
- **Pipeline**: the production agent (understand → hybrid schema retrieval → generate → sqlglot
  validation → read-only execution → up to 3 repairs), EXPLAIN approval gate off, one question at
  a time.
- **Metric**: execution accuracy, the agent's result set equals the gold result (column names
  ignored, numeric tolerance, row order checked only when the item has `order_matters`).
  Clarifications, errors and blocked queries are misses.
- **Models** (free tiers, zero API spend; runs of 2026-12-13):
  - Groq `openai/gpt-oss-120b`
  - Gemini `gemini-3.5-flash-lite`
- **Embedder**: the deterministic hash embedder (`fake-hash-v1`). Running a local embedding model
  was out of scope (cloud-only inference), so only the BM25 half of the hybrid retriever ranks
  tables. This matters below.

## Results

| Model | Exec. accuracy | Easy | Medium | Hard | Ignoring unrequested order | Valid SQL | Tokens / question | Latency p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Groq `gpt-oss-120b` | **71.7%** | 86.8% | 70.5% | 54.8% | 78.8% | 94.7% | 2071 | 12.9 s / 19.5 s |
| Gemini `3.5-flash-lite` | **68.1%** | 97.4% | 56.8% | 48.4% | 76.1% | 99.1% | 1501 | 18.1 s / 24.9 s |

- **The two models are not significantly different.** Paired comparison with Assay's statistics
  engine (`evals/assay_compare.py`, 95% bootstrap CI): accuracy +3.5 pp for gpt-oss-120b,
  CI [-5.3, +12.4] pp. Latency is significantly lower on Groq (-6.4 s per question, CI
  [-7.2, -5.5] s), though both latencies include the client-side pacing for free-tier rate limits.
- Accuracy falls with difficulty for both. Flash-Lite is near perfect on single-table questions
  but weaker on multi-table ones.
- Cost is $0 (free tiers). Tokens of failed provider calls are not counted (known gap in
  `graph._error`).
- The repair loop barely fired: 1 item per model needed a repair (Groq's succeeded, Gemini's
  did not). Almost every miss is SQL that is valid and runs but answers a slightly different
  question. Validation and repair cannot catch that.

## Failure analysis

Every miss (32 for gpt-oss-120b, 36 for Flash-Lite) was reviewed by comparing the agent's SQL
with the gold SQL and given one category. Labels and a one-line note per miss:
`apps/api/evals/case_study_failures.json`. `case_study.py` refuses to build the page if a miss is
unlabelled.

| Category | gpt-oss-120b | Flash-Lite |
|---|---:|---:|
| Right data, wrong shape (extra/missing columns, tie order) | 8 | 12 |
| Right rows, but the gold fixes an order the question does not ask for | 8 | 9 |
| Schema retrieval missed a needed table | 5 | 3 |
| Ambiguous question (clarification asked) | 5 | 0 |
| Aggregation error | 2 | 4 |
| Business rule missed (definition of revenue) | 1 | 3 |
| Date logic | 1 | 3 |
| Wrong join, table or column | 1 | 2 |
| Provider / format failure | 1 | 0 |

What the categories show:

- **Unrequested order: a dataset bug, not a model error.** In 8–9 misses per model the rows were
  right but the item has `order_matters: true` although the question asks for no order ("Which
  cities have at least 40 customers?"). This breaks the dataset's own rule. It is reported as the
  "ignoring unrequested order" column instead of fixing the gold after seeing the results.
  Fixing those flags is a follow-up.
- **Shape is the largest real category.** Models add helpful columns (names, emails, ids) or drop
  the ones the gold expects, pivot two rows into two columns, use weekday names instead of
  numbers, or break ties differently. A strict execution match counts all of these as wrong, and
  a human reader would accept many of them. The agent's prompt could state the expected output
  shape more firmly, but part of this is how strict the metric is.
- **Schema retrieval caused the hardest misses.** "Department" questions need the self-joined
  `categories` table. With only BM25 signal, retrieval sometimes returned `payments` or
  `shipments` instead. The model then grouped by leaf category id (q077, q083, q088 on Groq) or
  answered with a constant `SELECT 0` / `NULL` (q029, q062). A real embedding model, or a schema
  glossary mapping "department" to `categories.parent_id`, is the first thing to try.
- **Ambiguity: over-cautious clarifications.** gpt-oss-120b asked for clarification 5 times where
  the schema has the answer (`customers.segment = 'business'`, `categories.parent_id IS NULL`, the
  revenue rule in the schema comment). This is safe behaviour that costs accuracy. Flash-Lite
  never asked and guessed instead, sometimes wrongly (the business-rule misses).
- **Date logic**: month buckets returned as `'YYYY-MM'` text instead of a date. Month-over-month
  growth for 2025 was computed without December 2024, so January has no growth value (both
  models, q075).
- **Aggregation**: grouping by city without country (both models, q060), a ratio left as a
  fraction instead of a percentage, a per-customer average instead of one overall average, and
  `COUNT(*)` without the "late" filter.
- **Business rule**: revenue redefined through payments or shipments instead of the documented
  order-status rule, or recomputed from its parts.
- **Wrong join/column**: a LEFT JOIN that lists empty categories (both models, q043), and
  Flash-Lite inventing `customers.created_at` (3 repairs could not fix it).

## Ablations

Run with Gemini 3.5 Flash-Lite on a fixed 32-question subset (`evals/case_study_ablation_ids.json`,
stratified by difficulty and category), one component changed per variant. The run started on
gpt-oss-120b, but Groq's 200K tokens per day would have stretched it over two days; since the two
models are not significantly different, it moved to Flash-Lite (the partial Groq run is not used).

| Variant | Exec. accuracy | Δ acc. | Valid SQL | Schema recall | Input tok / question | Δ input | Latency p50 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `baseline` (hybrid retrieval, up to 3 repairs, zero-shot) | 68.8% | — | 96.9% | 100% | 1312 | — | 19.2 s |
| `no_retrieval` (full schema in every prompt) | 71.9% | +3.1 pp | 100% | 100% | 1666 | +27.0% | 21.7 s |
| `no_repair` (first failure ends the run) | 65.6% | −3.1 pp | 96.9% | 100% | 1301 | −0.8% | 18.5 s |
| `few_shot` (3 demo-DB examples) | 71.9% | +3.1 pp | 100% | 100% | 1691 | +28.9% | 19.7 s |

On 32 questions one answer is 3.1 pp, so every delta here is one question net and within noise:

- **Retrieval** cost no accuracy on this subset (recall 100%: no "department" question was drawn)
  and saved 21% of input tokens against the full schema. Per item, `no_retrieval` gained q016 and
  q060 and lost q047.
- **Repair** lost q012 and b03 when switched off and gained q096 by run-to-run variance; the
  repair loop matters rarely because Flash-Lite almost always writes valid SQL.
- **Few-shot** gained one question (q016) for 29% more input tokens. It stays off in production
  because the examples are specific to the demo schema.

## Honest limitations

- **One run per model, no repetitions.** Free-tier quotas make each full run slow: Groq allows
  200K tokens per day per model, about one full run.
- **Model choice was forced by free tiers.** Gemini 3.5 Flash allows 20 requests per day on the
  free tier, while a question needs about 3. It answered 4 of the first 9 questions before
  hitting the quota, so Flash-Lite replaced it. Groq no longer serves Quarry's former default
  (Llama 3.3 70B), and `gemini-2.5-flash` is closed to new keys; since T23 the code defaults to
  the two models measured here (`openai/gpt-oss-120b`, `gemini-3.5-flash-lite`).
- **Retrieval ran without a real embedding model**, so the retrieval misses overstate what the
  hybrid retriever does with real embeddings.
- **One synthetic schema and author-written questions**: useful for finding failure modes, not a
  score comparable with Spider or BIRD leaderboards.
- **Labels are one reviewer's judgement**, one category per miss. Several misses have two causes,
  for example wrong shape plus a recomputed measure.
- **Strict metric**: shape and unrequested-order misses mean the numbers understate how useful
  the answers are to a person, and the dataset's order flags need fixing.

## Reproduce

From `apps/api`, with the Docker DBs up, the analytics DB seeded, the catalog refreshed and
`GROQ_API_KEY` / `GEMINI_API_KEY` in the root `.env`:

```bash
LLM_PROVIDER=groq LLM_MODEL=openai/gpt-oss-120b uv run python -m quarry_api.evals.harness \
  --out evals/reports/t22/groq-gpt-oss-120b
LLM_PROVIDER=gemini LLM_MODEL=gemini-3.5-flash-lite uv run python -m quarry_api.evals.harness \
  --out evals/reports/t22/gemini-3.5-flash-lite
LLM_PROVIDER=gemini LLM_MODEL=gemini-3.5-flash-lite uv run python -m quarry_api.evals.ablations \
  --ids evals/case_study_ablation_ids.json --out evals/reports/t22/ablations
# a run stopped by a daily quota prints "N items pending": repeat it with --resume
uv run python -m quarry_api.evals.case_study      # checks labels -> apps/web/lib/caseStudyData.json
# paired comparison (from <assay>/apps/api, after `quarry_api.evals.assay results ... --label L`)
uv run python <quarry>/apps/api/evals/assay_compare.py BASE.json CANDIDATE.json --out cmp.md
```

Reports go to `apps/api/evals/reports/t22/` (git-ignored). Model outputs are not deterministic,
so a re-run reproduces the method and the order of magnitude, not every single answer.
