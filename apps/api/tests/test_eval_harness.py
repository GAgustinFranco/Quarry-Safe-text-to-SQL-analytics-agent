"""The execution-accuracy harness (T18).

The smoke test runs the real agent graph with the fake LLM over real dataset items, with an
in-memory executor, and writes both reports: it needs no DB, so CI runs it. The integration test
runs the CLI end to end with the oracle LLM on the seeded demo DB (skipped when unreachable).
"""

import hashlib
import json
from pathlib import Path

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT

from quarry_api.agent import AgentDeps, AgentState, AgentStatus, build_graph, prompts, run_agent
from quarry_api.catalog.retrieval import SchemaRetriever, build_catalog
from quarry_api.config import Settings
from quarry_api.evals.harness import (
    DEFAULT_DATASETS,
    EvalItem,
    ItemResult,
    build_report,
    compute_metrics,
    load_items,
    load_results,
    main,
    pending,
    run_eval,
    select_items,
    write_report,
)
from quarry_api.providers.base import Message
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import CostEstimate, ExecutionLimits, QueryResult
from quarry_api.sql.validator import Verdict, validate_sql

ITEMS = load_items(DEFAULT_DATASETS)


class HashExecutor:
    """In-memory stand-in for the DB: the result is a stable function of the validated SQL."""

    limits = ExecutionLimits(max_rows=100)

    async def execute_async(self, verdict: Verdict) -> QueryResult:
        assert verdict.ok and verdict.sql is not None
        value = int(hashlib.sha256(verdict.sql.encode()).hexdigest()[:6], 16)
        return QueryResult(columns=("value",), rows=[(value,)], truncated=None, elapsed_ms=1.0)

    async def explain_async(self, verdict: Verdict) -> CostEstimate:
        raise AssertionError("the harness runs without the approval gate")


def test_load_items_reads_both_datasets_and_appends_evidence() -> None:
    assert len(ITEMS) == 113
    assert {item.dataset for item in ITEMS} == {p.name for p in DEFAULT_DATASETS}
    bird = next(item for item in ITEMS if item.evidence)
    assert bird.prompt == f"{bird.question}\nEvidence: {bird.evidence}"
    plain = ITEMS[0]
    assert plain.evidence is None and plain.prompt == plain.question


def result(**overrides: object) -> ItemResult:
    base: dict[str, object] = {
        "id": "q", "dataset": "d", "difficulty": "easy", "category": "join", "status": "answered",
        "correct": True, "valid_sql": True, "repairs": 0, "latency_ms": 10.0, "input_tokens": 5,
        "output_tokens": 1, "cost_usd": 0.0, "sql": "SELECT 1", "reason": None,
    }  # fmt: skip
    return ItemResult(**{**base, **overrides})  # type: ignore[arg-type]


def test_metrics_rates_percentiles_and_repairs() -> None:
    results = [
        result(latency_ms=10.0),
        result(latency_ms=20.0, correct=False, repairs=1),
        result(latency_ms=30.0, correct=False, valid_sql=False, repairs=3, status="blocked"),
        result(latency_ms=40.0, correct=False, valid_sql=False, status="error"),
    ]
    m = compute_metrics(results)
    assert (m.items, m.execution_accuracy, m.valid_sql_rate, m.blocked_rate) == (4, 0.25, 0.5, 0.25)
    assert (m.repaired, m.repair_success_rate) == (2, 0.5)
    assert (m.latency_ms_p50, m.latency_ms_p95, m.latency_ms_mean) == (20.0, 40.0, 25.0)
    assert (m.input_tokens, m.output_tokens, m.tokens_per_item) == (20, 4, 6.0)
    assert m.statuses == {"answered": 2, "blocked": 1, "error": 1}
    assert compute_metrics([result()]).repair_success_rate is None
    assert compute_metrics([]).execution_accuracy == 0.0


def scripted_llm(items: list[EvalItem]) -> FakeLLM:
    """Gold SQL for most items; one needs a repair, one is wrong, one stays blocked."""
    repair_first, wrong, blocked = items[1].prompt, items[2].prompt, items[3].prompt
    gold = {item.prompt: item.sql for item in items}
    seen: set[str] = set()

    def respond(messages: list[Message]) -> str:
        system, user = messages[0].content + messages[1].content, messages[-1].content
        question = user.split("<question>\n", 1)[-1].split("\n</question>", 1)[0]
        if prompts.UNDERSTAND_SYSTEM in system:
            return json.dumps({"answerable": True, "question": question})
        if prompts.GENERATE_SYSTEM not in system and prompts.REPAIR_SYSTEM not in system:
            return "summary"
        sql = gold[question]
        if question == blocked:
            sql = "DELETE FROM customers"
        elif question == wrong:
            sql = "SELECT count(*) FROM products"
        elif question == repair_first and question not in seen:
            seen.add(question)
            sql = "SELECT * FROM pg_catalog.pg_user"
        return json.dumps({"sql": sql})

    return FakeLLM(respond)


async def test_smoke_runs_the_agent_with_the_fake_llm_and_writes_reports(tmp_path: Path) -> None:
    items = ITEMS[:4] + [i for i in ITEMS if i.difficulty == "hard"][:1]
    embedder = FakeEmbedder()
    executor = HashExecutor()
    deps = AgentDeps(
        llm=scripted_llm(items),
        retriever=SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder),
        executor=executor,
    )
    graph = build_graph(deps)

    async def agent(question: str) -> AgentState:
        return await run_agent(graph, question)

    async def gold(sql: str) -> QueryResult:
        return await executor.execute_async(validate_sql(sql, max_rows=101))

    results = await run_eval(items, agent, gold)
    by_id = {r.id: r for r in results}
    assert [by_id[i.id].status for i in items] == [
        "answered", "answered", "answered", "blocked", "answered"
    ]  # fmt: skip
    assert by_id[items[1].id].correct and by_id[items[1].id].repairs == 1
    assert not by_id[items[2].id].correct and by_id[items[2].id].reason == "values differ"
    assert by_id[items[3].id].repairs == 3 and not by_id[items[3].id].valid_sql

    meta = {"provider": "fake", "model": "fake-llm-v1", "datasets": ["x"], "items": 5,
            "max_repairs": 3, "generated_at": "now"}  # fmt: skip
    json_path, md_path = write_report(build_report(results, meta), tmp_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["overall"]["execution_accuracy"] == 0.6
    assert data["overall"]["blocked_rate"] == 0.2
    assert data["overall"]["repair_success_rate"] == 0.5
    assert set(data["by_difficulty"]) == {"easy", "hard"}
    assert len(data["items"]) == 5
    markdown = md_path.read_text(encoding="utf-8")
    assert "| **all** | 5 | 60.0% | 80.0% | 50.0% (2) | 20.0% |" in markdown
    assert f"| {items[3].id} | easy |" in markdown and "## Misses (2)" in markdown


@pytest.mark.integration
def test_cli_with_the_oracle_matches_every_gold_result(tmp_path: Path) -> None:
    try:
        psycopg.connect(Settings().analytics_conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    main(["--oracle", "--limit", "8", "--out", str(tmp_path)])
    data = json.loads((tmp_path / "execution_accuracy.json").read_text(encoding="utf-8"))
    assert data["meta"]["model"] == "fake-llm-v1 (oracle)"
    assert data["overall"]["items"] == 8
    assert data["overall"]["execution_accuracy"] == 1.0
    assert (tmp_path / "execution_accuracy.md").exists()


def test_select_items_keeps_listed_ids_in_dataset_order(tmp_path: Path) -> None:
    ids = tmp_path / "ids.json"
    ids.write_text(json.dumps([ITEMS[5].id, ITEMS[1].id]), encoding="utf-8")
    assert [i.id for i in select_items(ITEMS, ids, None)] == [ITEMS[1].id, ITEMS[5].id]
    assert len(select_items(ITEMS, None, 3)) == 3
    ids.write_text(json.dumps(["nope"]), encoding="utf-8")
    with pytest.raises(ValueError, match="nope"):
        select_items(ITEMS, ids, None)


def test_only_rate_limits_and_outages_are_transient() -> None:
    error = AgentStatus.ERROR.value
    assert result(status=error, reason="HTTP 429 after 4 attempt(s): quota").transient
    assert result(status=error, reason="HTTP 503 after 4 attempt(s): busy").transient
    assert result(status=error, reason="request failed: ReadTimeout").transient
    assert not result(status=error, reason="HTTP 400 after 1 attempt(s): bad").transient
    assert not result(status=error, reason="invalid JSON from the model").transient
    assert not result(status="answered", reason="HTTP 429 after 1 attempt(s)").transient


async def test_quota_streak_stops_the_run_and_resume_reruns_only_unfinished(
    tmp_path: Path,
) -> None:
    items = ITEMS[:6]
    calls: list[str] = []
    quota = {"left": 2}

    async def agent(question: str) -> AgentState:
        calls.append(question)
        if quota["left"] == 0:
            return {"status": AgentStatus.ERROR, "error": "HTTP 429 after 4 attempt(s): TPD"}
        quota["left"] -= 1
        return {"status": AgentStatus.ERROR, "error": "model replied nonsense"}

    async def gold(sql: str) -> QueryResult:
        return QueryResult(columns=("v",), rows=[(1,)], truncated=None, elapsed_ms=1.0)

    first = await run_eval(items, agent, gold, max_transient_streak=2)
    assert len(calls) == 4 and len(first) == 4  # 2 model errors, 2 quota errors, then stop
    assert pending(items, first) == 4

    meta = {"provider": "p", "model": "m"}
    report = tmp_path / "execution_accuracy.json"
    report.write_text(json.dumps(build_report(first, meta).to_json()), encoding="utf-8")
    previous = load_results(report, meta)
    calls.clear()
    quota["left"] = 10
    second = await run_eval(items, agent, gold, previous=previous, max_transient_streak=2)
    assert len(calls) == 4  # the two model errors are kept, never re-run
    assert [r.id for r in second] == [i.id for i in items] and pending(items, second) == 0
    with pytest.raises(ValueError, match="model"):
        load_results(report, {"provider": "p", "model": "other"})
