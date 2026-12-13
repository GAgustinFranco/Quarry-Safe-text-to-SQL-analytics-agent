"""Ablations (T21): the agent switches, the few-shot examples and the side-by-side report.

The smoke test runs the real graph per variant with a scripted fake LLM and an in-memory executor
(no DB, so CI runs it). The integration test runs the CLI with the oracle LLM on the demo DB.
"""

import json
from pathlib import Path

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT
from test_eval_harness import ITEMS, HashExecutor

from quarry_api.agent import AgentDeps, AgentState, build_graph, prompts, run_agent
from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.retrieval import FullSchema, SchemaRetriever, build_catalog
from quarry_api.config import Settings
from quarry_api.evals.ablations import (
    VARIANTS_BY_NAME,
    AblationReport,
    gold_tables,
    main,
    run_variant,
    summarize,
    write_ablations,
)
from quarry_api.evals.harness import EvalItem
from quarry_api.providers.base import Message
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import QueryResult
from quarry_api.sql.validator import validate_sql


def test_gold_tables_skips_cte_names() -> None:
    sql = (
        "WITH t AS (SELECT o.customer_id FROM orders AS o JOIN payments AS p "
        "ON p.order_id = o.order_id) SELECT COUNT(*) FROM t JOIN customers AS c "
        "ON c.customer_id = t.customer_id"
    )
    assert gold_tables(sql) == {"orders", "payments", "customers"}


def test_few_shot_examples_are_valid_and_not_eval_items() -> None:
    questions = {item.question.strip().lower() for item in ITEMS}
    sqls = {" ".join(item.sql.split()).lower() for item in ITEMS}
    for example in prompts.DEMO_EXAMPLES:
        assert example.question.strip().lower() not in questions
        assert " ".join(example.sql.split()).lower() not in sqls
        assert validate_sql(example.sql, allowed_tables=ALLOWED_TABLES).ok


def test_examples_extend_only_the_generation_system_prompt() -> None:
    plain = prompts.generate_messages("q", "schema")
    shot = prompts.generate_messages("q", "schema", examples=prompts.DEMO_EXAMPLES)
    assert plain[0].content == prompts.GENERATE_SYSTEM
    assert shot[0].content.startswith(prompts.GENERATE_SYSTEM)
    assert all(e.sql in shot[0].content for e in prompts.DEMO_EXAMPLES)
    assert shot[1] == plain[1]  # the untrusted user block is unchanged


async def test_full_schema_has_every_table_column_and_join() -> None:
    catalog = await build_catalog(SNAPSHOT, FakeEmbedder())
    schema = await FullSchema(catalog).retrieve("anything")
    assert schema.table_names == {t.name for t in SNAPSHOT}
    assert len(schema.column_names) == sum(len(t.columns) for t in SNAPSHOT)
    assert len(schema.joins) == sum(len(t.foreign_keys) for t in SNAPSHOT)


def first_try_fails_llm(items: list[EvalItem]) -> FakeLLM:
    """Gold SQL, except that the first generation of every item is rejected by the validator."""
    gold = {item.prompt: item.sql for item in items}

    def respond(messages: list[Message]) -> str:
        system = "\n".join(m.content for m in messages if m.role == "system")
        user = messages[-1].content
        question = user.split("<question>\n", 1)[-1].split("\n</question>", 1)[0]
        if prompts.UNDERSTAND_SYSTEM in system:
            return json.dumps({"answerable": True, "question": question})
        if prompts.GENERATE_SYSTEM in system:
            return json.dumps({"sql": "SELECT * FROM pg_catalog.pg_user"})
        if prompts.REPAIR_SYSTEM in system:
            return json.dumps({"sql": gold[question]})
        return "summary"

    return FakeLLM(respond)


async def test_variants_change_repairs_schema_and_prompt_size(tmp_path: Path) -> None:
    fixture_tables = {t.name for t in SNAPSHOT}
    items = [i for i in ITEMS if gold_tables(i.sql) <= fixture_tables][:3]
    embedder = FakeEmbedder()
    catalog = await build_catalog(SNAPSHOT, embedder)
    executor = HashExecutor()

    async def gold(sql: str) -> QueryResult:
        return await executor.execute_async(validate_sql(sql, max_rows=101))

    summaries = []
    for name in ("baseline", "no_retrieval", "no_repair", "few_shot"):
        variant = VARIANTS_BY_NAME[name]
        # One table per question: the small fixture catalog would otherwise be retrieved whole.
        narrow = SchemaRetriever(catalog, embedder, top_tables=1, max_tables=1)
        retriever = narrow if variant.retrieval else FullSchema(catalog)
        deps = AgentDeps(
            llm=first_try_fails_llm(items),
            retriever=retriever,
            executor=executor,
            max_repairs=variant.max_repairs,
            examples=prompts.DEMO_EXAMPLES if variant.few_shot else (),
        )
        graph = build_graph(deps)

        async def agent(question: str, graph: object = graph) -> AgentState:
            return await run_agent(graph, question)  # type: ignore[arg-type]

        results, recall, reached = await run_variant(items, agent, gold)
        summaries.append(summarize(variant, results, recall, reached))

    base, full, no_repair, few_shot = summaries
    assert base.metrics.execution_accuracy == 1.0 and base.metrics.repaired == 3
    assert no_repair.metrics.execution_accuracy == 0.0
    assert no_repair.metrics.statuses == {"blocked": 3}
    assert full.schema_recall == 1.0 and full.schema_items == 3
    assert full.input_tokens_per_item > base.input_tokens_per_item
    assert few_shot.input_tokens_per_item > base.input_tokens_per_item

    meta = {"provider": "fake", "model": "fake-llm-v1", "embedder": "fake", "datasets": ["x"],
            "items": 3, "generated_at": "now"}  # fmt: skip
    json_path, md_path = write_ablations(AblationReport(meta, summaries), tmp_path)
    assert [v["variant"] for v in json.loads(json_path.read_text("utf-8"))["variants"]] == [
        "baseline", "no_retrieval", "no_repair", "few_shot"
    ]  # fmt: skip
    markdown = md_path.read_text(encoding="utf-8")
    assert "| `baseline` | 100.0% | +0.0 pp |" in markdown
    assert "| `no_repair` | 0.0% | -100.0 pp | 0.0% | — | 100.0% |" in markdown


@pytest.mark.integration
def test_cli_with_the_oracle_writes_one_report_per_variant(tmp_path: Path) -> None:
    try:
        psycopg.connect(Settings().analytics_conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    args = ["--oracle", "--limit", "4", "--out", str(tmp_path)]
    main([*args, "--variant", "no_retrieval", "--variant", "baseline"])
    data = json.loads((tmp_path / "ablations.json").read_text(encoding="utf-8"))
    assert [v["variant"] for v in data["variants"]] == ["baseline", "no_retrieval"]
    assert all(v["metrics"]["execution_accuracy"] == 1.0 for v in data["variants"])
    assert data["variants"][1]["schema_recall"] == 1.0
    for name in ("baseline", "no_retrieval"):
        assert (tmp_path / name / "execution_accuracy.json").exists()
