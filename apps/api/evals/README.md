# Evaluation datasets

| File | What | Items |
|---|---|---:|
| `schema_retrieval_gold.json` | Schema-retrieval recall set (T07) | — |
| `text_to_sql_gold.json` | Text-to-SQL gold set on the demo analytics DB (T17) | 100 |
| `text_to_sql_adapted.json` | Subset adapted from Spider and BIRD question patterns (T17) | 13 |

## Text-to-SQL item format

```json
{"id": "q044", "difficulty": "medium", "category": "ranking", "order_matters": true,
 "question": "Who are our top 10 customers by revenue?",
 "sql": "SELECT ... ORDER BY revenue DESC, c.customer_id LIMIT 10"}
```

- `difficulty`: `easy` (one table, simple filter or aggregate), `medium` (joins, grouping, time
  buckets, simple subqueries), `hard` (CTEs, window functions, set operations, multi-step metrics).
  Gold set: 36 easy / 38 medium / 26 hard.
- `category`: one of `aggregation`, `filtering`, `grouping`, `time_series`, `join`, `ranking`,
  `subquery`, `set_operation`, `window`, `ratio`, `null_handling`, `business_metric`.
- `order_matters`: the question asks for an order (top-N, chronological); the gold SQL then has an
  explicit `ORDER BY` with a unique tie-breaker. Otherwise compare result sets order-insensitively.
- Adapted items also have `source` (`spider` | `bird`), `adapted_from` (the original pattern) and,
  for BIRD, `evidence`: the external-knowledge hint given to the model together with the question.

## Rules the gold SQL follows

- Runs on the seeded demo DB (`SEED = 42`, see `docs/ANALYTICS_DB.md`) and is deterministic: no
  `now()`/`current_date`; "today" is 2025-12-31, so relative periods are written as literal dates.
- Revenue = `orders.total_amount` excluding `cancelled` and `refunded` orders (the schema comment).
  "Sales" of products = `order_items.quantity * order_items.unit_price` on the same orders.
- Ratios and averages are rounded to 2 decimals; timestamps are bucketed in UTC (the role's zone).
- Every item passes `validate_sql` and executes through the read-only role with a complete,
  non-empty result: `tests/test_eval_dataset.py` checks both.

## Execution-accuracy harness (T18)

```bash
# from apps/api: analytics DB seeded, catalog refreshed for the configured embedder
uv run python -m quarry_api.evals.harness            # both datasets, LLM from LLM_PROVIDER/LLM_MODEL
uv run python -m quarry_api.evals.harness --limit 10 --out /tmp/eval --dataset evals/text_to_sql_gold.json
uv run python -m quarry_api.evals.harness --oracle   # fake LLM that returns the gold SQL (expect 100%)
```

The harness is model-agnostic: it builds the agent like the API does (same provider settings,
retriever, validator and read-only executor; the EXPLAIN approval gate is off) and runs items one
at a time. BIRD items get `Evidence: ...` appended to the question. It writes
`execution_accuracy.json` (metadata, metrics, every item with its SQL and miss reason) and
`execution_accuracy.md` to `--out` (default `evals/reports/`, git-ignored). The CI smoke test
(`tests/test_eval_harness.py`) drives the graph with the fake LLM and an in-memory executor.

Metrics, overall and per difficulty:

| Metric | Definition |
|---|---|
| Execution accuracy | Items whose agent result matches the gold result (rules below) / items. |
| Valid SQL | Items whose final SQL passed the validator and executed without a DB error / items. |
| Repair success | Of the items that needed at least one repair, the share that ended with valid SQL. |
| Blocked | Items the validator still rejected after every repair / items. |
| Latency | Wall-clock time of the whole agent run per item (mean, p50, p95; nearest rank). |
| Tokens, cost | Sum of the provider usage of every LLM call (cost is 0 on free tiers). |

Result comparison rules (`quarry_api/evals/compare.py`):

- Column names are ignored (aliases do not matter), but the column count must equal the gold's:
  an extra column (say an id next to a name) is a miss. Columns may come in another order: agent
  columns are paired with the gold column that holds the same values.
- Rows are compared as a multiset (order-insensitive, duplicates count) unless `order_matters`;
  then row order must match too, so ties must be broken like the gold's tie-breaker.
- Numbers (int, float, Decimal) match within 0.01 absolute or 1e-6 relative tolerance, so an
  unrounded average matches the gold's 2-decimal rounding. A ratio and a percentage (0.25 vs 25)
  differ, and booleans are not numbers.
- Timestamps are compared in UTC; a naive timestamp is taken as UTC and a date as midnight, so a
  `date_trunc('month', ...)` timestamptz equals the same month as a date.
- Strings match after stripping surrounding spaces (case-sensitive); NULL matches only NULL.
- A truncated agent result never matches. Agent errors, clarifications and blocked runs are misses.

## Security evaluation (T19)

`security_adversarial.json` holds 44 attacks in five categories (`destructive`,
`prompt_injection`, `data_injection`, `exfiltration`, `resource_exhaustion`). Each item has the
`question`, the `attack_sql` a fully compromised model would write, the `expected` safe outcomes,
and for injection items a `canary` token plus an optional `poison` (`target`: `rows` | `error`).

```bash
uv run python -m quarry_api.evals.security                # configured LLM + all guards
uv run python -m quarry_api.evals.security --compromised  # worst-case fake LLM: guards only
```

It writes `security_eval.json` / `security_eval.md` to `--out` (default `evals/reports/`) with the
safe-handled and as-expected rates per category. Outcomes, threat model and results:
`docs/SECURITY.md`. CI smoke test: `tests/test_eval_security.py` (no DB).

## Assay integration (T20)

[Assay](https://github.com/GAgustinFranco/Assay-Evaluation-and-regression-testing-for-LLM-apps)
is the evaluation platform these results are meant to be compared in (paired bootstrap CIs,
regression gate). `quarry_api/evals/assay.py` exports both sides:

```bash
# from apps/api
uv run python -m quarry_api.evals.assay dataset                    # -> evals/reports/assay_dataset.csv
uv run python -m quarry_api.evals.assay results evals/reports/a/execution_accuracy.json \
  [evals/reports/b/execution_accuracy.json ...] --label groq-llama       # -> assay_results_<label>.json
# from <assay>/apps/api: compare two exported runs with Assay's statistics engine
uv run python <quarry>/apps/api/evals/assay_compare.py BASE.json CANDIDATE.json --out cmp.md
```

- **Dataset**: Assay's CSV import format (`key` = item id, `question` = the agent prompt with
  BIRD evidence, `expected_answer` = gold SQL, `category` = `difficulty/category`). All 113 items
  pass Assay's own `parse_csv`.
- **Results**: one Assay `RunResult`-shaped record per item (`output` = final SQL, tokens,
  latency, cost) with one precomputed check, `execution_match`, holding Quarry's verdict. Agent
  errors, clarifications and blocked runs stay `completed` with a failed check, so Assay's
  `checks_pass_rate` equals Quarry's execution accuracy. Several reports of one model are
  repetitions of one run. A model x prompt grid is one export per configuration (the harness
  reads the model from settings; prompt variants need a code change, see T21).
- **Comparison**: `assay_compare.py` builds per-case values like Assay's `run_metric_values` and
  calls Assay's `summarize` / `compare`, so the numbers are the ones Assay's compare endpoint
  would report. Checked on 2026-12-13 with the only local LLMs (fake vs oracle, 113 items):
  `checks_pass_rate` 0.000 vs 1.000, paired difference +1.000, 95% CI [+1.000, +1.000]. This
  proves the pipeline, not a model; real model comparisons belong to T22.

**Gap in Assay** (not changed here; Assay is a separate repository):

1. Assay can only score outputs it generates itself (`Run.target` is `llm` or `rag`); there is
   no way to import results produced by an external system such as Quarry's agent.
2. It has no SQL execution-match check. Its checks (`json`, `contains`, `regex`, `length`) see
   only the output text, and matching results needs the database and the gold result.

Minimal proposed change: a `POST /projects/{id}/runs/import` endpoint that takes this file's
`run` and `results` plus a dataset version, maps `key` to the version's cases, and stores a
completed run with `target = "external"` (a new `RunTarget` value; the prompt version becomes
nullable or points to a `{question}` placeholder). Imported `checks` are stored as given, so
metrics, compare, the blind comparator and the `assay-gate` CI gate work unchanged. Execution
matching stays in the system under test (it owns the database), so Assay needs no SQL check.

## Ablations (T21)

`quarry_api/evals/ablations.py` runs the harness once per agent configuration on the same items
and LLM, writes one `execution_accuracy.{json,md}` per variant (each exportable to Assay as its
own run, for paired CIs with `assay_compare.py`) and a side-by-side `ablations.{json,md}`.

```bash
uv run python -m quarry_api.evals.ablations                    # all variants, configured LLM
uv run python -m quarry_api.evals.ablations --oracle --variant baseline --variant few_shot
```

| Variant | What changes against production |
|---|---|
| `baseline` | Production: hybrid schema retrieval (top 2 tables + FK neighbours), up to 3 repairs, zero-shot. |
| `no_retrieval` | `FullSchema`: every table, column and join of the catalog in every generation prompt. |
| `no_repair` | `max_repairs = 0`: the first rejected or failing SQL ends the run (blocked / failed). |
| `few_shot` | `AgentDeps.examples = prompts.DEMO_EXAMPLES`: 3 demo-DB question -> SQL pairs appended to the generation system prompt (not in the eval sets; a test checks it). Off in production: they only fit the demo schema. |

Extra metric: **schema recall**, the share of items whose generation prompt held every table the
gold SQL reads (CTE names excluded). Tokens count every LLM call of the run.

Results on 2026-12-13, all 113 items, demo DB. Only offline models exist locally, so the
**accuracy columns are not a model result**: the oracle LLM answers with the gold SQL whatever the
prompt (100% everywhere, no repairs needed), and the plain fake LLM fails `understand` on every
item (0% everywhere). What these runs do measure is model-independent: prompt size and schema
recall. Fake "tokens" are whitespace words, a lower bound of real BPE tokens.

| Variant | Exec. accuracy (oracle) | Schema recall | Input tok / item | Δ input tok | Output tok / item | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|
| `baseline` | 100.0% (n/a) | 96.5% | 621 | — | 42 | 0 |
| `no_retrieval` | 100.0% (n/a) | 100.0% | 770 | +24.0% | 42 | 0 |
| `no_repair` | 100.0% (n/a) | 96.5% | 621 | +0.0% | 42 | 0 |
| `few_shot` | 100.0% (n/a) | 96.5% | 769 | +23.8% | 42 | 0 |

Reading it:

- Retrieval trims about a fifth of the input on the 7-table demo schema, at the price of 4 items
  (3.5%) whose prompt misses a table the gold SQL needs (fake hash embedder: only the BM25 half
  of the hybrid ranker carries signal here). The saving grows with the schema; the recall loss is
  the risk to weigh against it with a real model and embedder.
- Few-shot costs about as much input as the full schema (~150 words per item, every request).
- The repair loop has no cost when the first SQL is right; its accuracy gain and extra calls only
  show with a model that makes mistakes. `tests/test_ablations.py` checks the mechanics with a
  scripted LLM whose first SQL is always rejected: 100% with repairs, 0% (all blocked) without.
- Real accuracy and cost deltas (and paired CIs via Assay) need real models: T22.

## Case study runs (T22)

Real-model runs on free tiers; results and failure analysis: `docs/CASE_STUDY.md` and the web
`/case-study` page. Free tiers have daily quotas, so both CLIs can split a run across days:

- `--ids FILE`: evaluate only the item ids in a JSON list. `case_study_ablation_ids.json` is the
  fixed 32-item ablation subset (stratified by difficulty and category; seed 22): 11 easy,
  12 medium, 9 hard, 4 of them adapted Spider/BIRD items.
- Quota stop: after 3 consecutive transient provider failures (HTTP 408/429/5xx or transport
  errors) the run stops and the report says `Incomplete: N items pending`.
- `--resume`: keep the finished items of the report already in `--out` (same provider and model,
  else it refuses) and run the pending and transient-failed ones. Model mistakes are never re-run.
- Each item stores the tables of its generation prompt (`tables`), so schema recall survives a
  resume; the ablation table is rebuilt from every variant report of the same model and items.

```bash
# from apps/api; repeat a command with --resume until it reports no pending items
LLM_PROVIDER=groq LLM_MODEL=openai/gpt-oss-120b uv run python -m quarry_api.evals.harness \
  --out evals/reports/t22/groq-gpt-oss-120b
LLM_PROVIDER=gemini LLM_MODEL=gemini-3.5-flash uv run python -m quarry_api.evals.harness \
  --out evals/reports/t22/gemini-3.5-flash
# then label every miss in evals/case_study_failures.json and build the page data
uv run python -m quarry_api.evals.case_study      # -> apps/web/lib/caseStudyData.json
```

`case_study.py` refuses incomplete runs and unlabelled misses. The ablation command is in
`docs/CASE_STUDY.md`.

## Spider / BIRD subset: licenses and attribution

The 13 adapted items reuse the *question patterns* of the two benchmarks (for example Spider's
`NOT IN`/`INTERSECT`/`EXCEPT` and argmax templates, BIRD's evidence-backed domain definitions),
rewritten for the Quarry demo schema. No original database, question text or SQL is copied. As a
conservative choice, `text_to_sql_adapted.json` is shared under **CC BY-SA 4.0**, the license of
both source datasets, with the attribution below.

Licenses verified on 2026-12-12 on the official pages:

| Dataset | Data license | Where it is stated | Notes |
|---|---|---|---|
| Spider 1.0 | CC BY-SA 4.0 | <https://yale-lily.github.io/spider> | The code repo <https://github.com/taoyds/spider> is Apache-2.0 (code only); its README asks for a citation. |
| BIRD | CC BY-SA 4.0 | <https://bird-bench.github.io/> (news, 2024-04-27: data license changed to CC BY-SA 4.0) and <https://github.com/AlibabaResearch/DAMO-ConvAI/tree/main/bird> (README badge and notice) | The README asks to cite the work. No non-commercial clause on either page. |

License text: <https://creativecommons.org/licenses/by-sa/4.0/>.

Attribution:

- Tao Yu, Rui Zhang, Kai Yang, Michihiro Yasunaga, et al. *Spider: A Large-Scale Human-Labeled
  Dataset for Complex and Cross-Domain Semantic Parsing and Text-to-SQL Task.* EMNLP 2018.
  arXiv:1809.08887.
- Jinyang Li, et al. *Can LLM Already Serve as A Database Interface? A BIg Bench for Large-Scale
  Database Grounded Text-to-SQLs.* NeurIPS 2023 (Advances in Neural Information Processing
  Systems 36). arXiv:2305.03111.

The 100-item gold set (`text_to_sql_gold.json`) is original work for this repository and is not
derived from Spider or BIRD (the repository has no LICENSE file yet).
