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
