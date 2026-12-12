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
