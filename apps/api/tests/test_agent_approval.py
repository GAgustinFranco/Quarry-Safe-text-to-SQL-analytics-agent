"""Human-in-the-loop approval: cost gate, interrupt and resume (in-memory checkpointer, no DB)."""

import datetime
import uuid
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import cast

import pytest
from catalog_fixtures import SNAPSHOT
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError
from test_agent_graph import (
    GOOD_SQL,
    OK_RESULT,
    QUESTION,
    ScriptedExecutor,
    db_error,
    draft,
    understood,
)

from quarry_api.agent import (
    AgentDeps,
    AgentState,
    AgentStatus,
    ApprovalDecision,
    ApprovalRequest,
    Attempt,
    ChartSpec,
    build_graph,
    get_run_state,
    resume_agent,
    run_agent,
)
from quarry_api.agent.checkpoint import make_serializer
from quarry_api.agent.events import Done, final_events
from quarry_api.agent.graph import AgentGraph
from quarry_api.catalog.retrieval import SchemaRetriever, build_catalog
from quarry_api.providers.base import Usage
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import ErrorKind, ExecutionError, QueryResult, Truncation
from quarry_api.sql.validator import Verdict, Violation

THRESHOLD = 1_000.0
NORMALIZED = "SELECT COUNT(*) AS customers FROM customers LIMIT 101"


async def make_graph(
    script: list[str],
    costs: Sequence[float | ExecutionError],
    outcomes: Sequence[QueryResult | ExecutionError] = (OK_RESULT,),
) -> tuple[AgentGraph, FakeLLM, ScriptedExecutor]:
    embedder = FakeEmbedder()
    retriever = SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder)
    llm, executor = FakeLLM(script), ScriptedExecutor(outcomes, costs)
    deps = AgentDeps(llm=llm, retriever=retriever, executor=executor, approval_threshold=THRESHOLD)
    return build_graph(deps, InMemorySaver(serde=make_serializer())), llm, executor


async def paused(
    script: list[str], outcomes: Sequence[QueryResult | ExecutionError] = (OK_RESULT,)
) -> tuple[AgentGraph, FakeLLM, ScriptedExecutor, str, AgentState]:
    graph, llm, executor = await make_graph(script, [50_000.0], outcomes)
    thread = str(uuid.uuid4())
    state = await run_agent(graph, QUESTION, thread_id=thread)
    return graph, llm, executor, thread, state


async def test_cheap_query_runs_without_pausing() -> None:
    graph, _, executor = await make_graph([understood(), draft(GOOD_SQL), "42."], [12.5])
    state = await run_agent(graph, QUESTION, thread_id="cheap")

    assert state["status"] is AgentStatus.ANSWERED
    assert state["cost"] == 12.5 and state["approval"] is None
    assert executor.explained == executor.executed == [NORMALIZED]


async def test_costly_query_pauses_before_execution() -> None:
    _, _, executor, _, state = await paused([understood(), draft(GOOD_SQL)])

    assert state["status"] is AgentStatus.AWAITING_APPROVAL
    assert state["approval"] == ApprovalRequest(NORMALIZED, 50_000.0, THRESHOLD)
    assert executor.explained == [NORMALIZED] and executor.executed == []


async def test_approve_resumes_and_executes_the_validated_sql() -> None:
    graph, _, executor, thread, _ = await paused([understood(), draft(GOOD_SQL), "42 customers."])
    state = await resume_agent(graph, thread, ApprovalDecision(action="approve"))

    assert state["status"] is AgentStatus.ANSWERED
    assert state["decision"] == "approve"
    assert state["summary"] == "42 customers."
    assert executor.executed == [NORMALIZED]
    assert len(executor.explained) == 1  # resuming does not re-run EXPLAIN


async def test_reject_ends_without_touching_the_db() -> None:
    graph, llm, executor, thread, _ = await paused([understood(), draft(GOOD_SQL)])
    state = await resume_agent(graph, thread, ApprovalDecision(action="reject"))

    assert state["status"] is AgentStatus.REJECTED
    assert executor.executed == [] and len(llm.calls) == 2


async def test_edit_runs_the_revalidated_human_sql() -> None:
    graph, _, executor, thread, _ = await paused([understood(), draft(GOOD_SQL), "Done."])
    edited = "SELECT country, count(*) AS n FROM customers GROUP BY country"
    state = await resume_agent(graph, thread, ApprovalDecision(action="edit", sql=edited))

    assert state["status"] is AgentStatus.ANSWERED
    assert state["decision"] == "edit"
    # The executor got the validator's normalized SQL with the row cap, not the raw edit.
    assert executor.executed == [
        "SELECT country, COUNT(*) AS n FROM customers GROUP BY country LIMIT 101"
    ]


@pytest.mark.parametrize(
    "edited",
    ["DELETE FROM customers", "SELECT 1; DROP TABLE customers", "SELECT * FROM pg_user"],
)
async def test_unsafe_edit_is_blocked_and_never_executed(edited: str) -> None:
    graph, llm, executor, thread, _ = await paused([understood(), draft(GOOD_SQL)])
    state = await resume_agent(graph, thread, ApprovalDecision(action="edit", sql=edited))

    assert state["status"] is AgentStatus.BLOCKED
    assert state["attempts"][-1].stage == "validation"
    assert executor.executed == [] and len(llm.calls) == 2  # no LLM rewrite of human SQL


async def test_resume_without_a_pending_approval_is_refused() -> None:
    graph, _, _ = await make_graph([understood(), draft(GOOD_SQL), "42."], [1.0])
    await run_agent(graph, QUESTION, thread_id="done")

    with pytest.raises(ValueError, match="not waiting for approval"):
        await resume_agent(graph, "done", ApprovalDecision(action="approve"))


async def test_explain_error_is_fed_back_to_repair() -> None:
    error = db_error(ErrorKind.UNDEFINED_COLUMN, 'column "nme" does not exist')
    script = [understood(), draft("SELECT count(nme) FROM customers"), draft(GOOD_SQL), "42."]
    graph, llm, executor = await make_graph(script, [error, 5.0])
    state = await run_agent(graph, QUESTION, thread_id="repair")

    assert state["status"] is AgentStatus.ANSWERED
    assert state["repairs"] == 1
    assert 'column "nme" does not exist' in llm.calls[2][-1].content
    assert executor.executed == [NORMALIZED]


async def test_repaired_query_is_gated_again() -> None:
    error = db_error(ErrorKind.TIMEOUT, "query exceeded 5000 ms")
    graph, _, executor = await make_graph(
        [understood(), draft(GOOD_SQL), draft(GOOD_SQL)], [50_000.0, 60_000.0], [error]
    )
    state = await run_agent(graph, QUESTION, thread_id="again")
    state = await resume_agent(graph, "again", ApprovalDecision(action="approve"))

    assert state["status"] is AgentStatus.AWAITING_APPROVAL
    assert state["approval"] is not None and state["approval"].cost == 60_000.0
    assert len(executor.executed) == 1


async def test_gate_needs_a_checkpointer() -> None:
    embedder = FakeEmbedder()
    retriever = SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder)
    deps = AgentDeps(
        llm=FakeLLM([]), retriever=retriever, executor=ScriptedExecutor([]), approval_threshold=1
    )
    with pytest.raises(ValueError, match="checkpointer"):
        build_graph(deps)


@pytest.mark.parametrize(
    ("action", "sql"),
    [("edit", None), ("edit", "  "), ("approve", "SELECT 1"), ("reject", "SELECT 1")],
)
def test_decision_requires_sql_only_for_edit(action: str, sql: str | None) -> None:
    with pytest.raises(ValidationError):
        ApprovalDecision.model_validate({"action": action, "sql": sql})


def test_serializer_round_trips_state_types_without_warnings() -> None:
    serde = make_serializer()
    values = [
        QueryResult(
            ("total", "day"),
            [(Decimal("1.50"), datetime.date(2025, 1, 2))],
            Truncation.ROW_LIMIT,
            3.0,
        ),
        Verdict(True, "ok", None, "SELECT 1", ("customers",), 5),
        Verdict(False, "no", Violation.DATA_MODIFYING),
        Attempt("SELECT 1", "execution", "boom", "timeout"),
        Usage("fake", "m", 1, 2, 3.0, 0.0),
        ApprovalRequest("SELECT 1", 2.0, 1.0),
        AgentStatus.ANSWERED,
        ChartSpec(type="line", x="day", y=["total"], source="rules"),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for value in values:
            assert serde.loads_typed(serde.dumps_typed(value)) == value


@dataclass(frozen=True)
class NotAllowed:
    x: int


def test_serializer_does_not_revive_unlisted_types() -> None:
    serde = make_serializer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert serde.loads_typed(serde.dumps_typed(NotAllowed(1))) == {"x": 1}


class StoredGraph:
    """A graph whose checkpoint holds `status` as a plain string, as AsyncPostgresSaver returns it
    (it stores str channel values inline as JSON, so a StrEnum comes back as str)."""

    def __init__(self, values: dict[str, object]) -> None:
        self.values = values

    async def aget_state(self, config: object) -> SimpleNamespace:
        return SimpleNamespace(values=self.values, interrupts=(), metadata={"user_id": "u"})


async def test_stored_run_state_restores_the_status_enum() -> None:
    chart = ChartSpec(type="single_value", y=["customers"], source="rules")
    graph = StoredGraph({"status": "answered", "result": OK_RESULT, "chart": chart})
    state, metadata = await get_run_state(cast(AgentGraph, graph), "stored")

    assert state["status"] is AgentStatus.ANSWERED
    assert metadata == {"user_id": "u"}
    done = final_events("stored", state)[-1]
    assert isinstance(done, Done) and done.rows and done.chart == chart
