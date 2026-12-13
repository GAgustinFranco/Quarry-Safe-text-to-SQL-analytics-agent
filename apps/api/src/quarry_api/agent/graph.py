"""The text-to-SQL agent as a LangGraph state machine.

understand -> retrieve -> generate -> validate -> [estimate -> approve] -> execute -> summarize
                                        ^   |                                 |
                                        |   v                                 v
                                        +-- repair <--------------------------+  (max `max_repairs`)

`chart` runs between execute and summarize: it picks a chart from the result shape with
deterministic rules and asks the LLM only when the shape is ambiguous (see `agent/chart.py`).

With `approval_threshold` set, `estimate` runs EXPLAIN and `approve` pauses the run (LangGraph
`interrupt`) when the planner cost exceeds it. A checkpointer persists the paused state, so the run
resumes after a process restart with `resume_agent(graph, thread_id, decision)`: approve, reject,
or edit (the edited SQL is validated again before it can run).

Follow-ups: `run_agent(..., history=turns)` renders the latest conversation turns into a bounded
`history` text (see `agent/conversation.py`) that `understand` uses to make the question standalone
and `generate` uses to rewrite the previous SQL. Later nodes only see the standalone `task`.

Every LLM call goes through our provider layer (`complete_structured` / `LLMProvider.complete`).
Only a passing validator `Verdict` reaches the executor, and it runs `verdict.sql`, never the raw
LLM string. Nodes return partial state updates; `attempts` and `usages` accumulate via reducers.
"""

import operator
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Literal, Protocol, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, model_validator

from quarry_api.agent import prompts
from quarry_api.agent.chart import ChartSpec, recommend_chart
from quarry_api.agent.conversation import Turn, render_history
from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.retrieval import RetrievedSchema
from quarry_api.providers.base import LLMProvider, Message, ProviderError, Usage
from quarry_api.providers.structured import complete_structured
from quarry_api.sql.executor import CostEstimate, ExecutionError, ExecutionLimits, QueryResult
from quarry_api.sql.validator import Verdict, validate_sql

MAX_REPAIRS = 3


class AgentStatus(StrEnum):
    """Terminal outcome of a run (absent while the run is in progress)."""

    ANSWERED = "answered"
    NEEDS_CLARIFICATION = "needs_clarification"
    BLOCKED = "blocked"  # validator kept rejecting the SQL after every repair
    FAILED = "failed"  # execution error that is not repairable, or repairs exhausted
    ERROR = "error"  # provider/infrastructure failure
    REJECTED = "rejected"  # a human rejected the costly query
    # Returned by run_agent/resume_agent while paused; never stored in the graph state.
    AWAITING_APPROVAL = "awaiting_approval"


@dataclass(frozen=True)
class Attempt:
    """One SQL candidate and what happened to it (for streaming and the audit log)."""

    sql: str
    stage: Literal["validation", "execution", "ok"]
    error: str | None = None
    code: str | None = None  # Violation or ErrorKind value


@dataclass(frozen=True)
class ApprovalRequest:
    """What a human must decide on: the validated SQL and why it needs approval."""

    sql: str
    cost: float
    threshold: float


class ApprovalDecision(BaseModel):
    """A human decision on a paused run; `edit` replaces the SQL (validated again first)."""

    action: Literal["approve", "reject", "edit"]
    sql: str | None = None

    @model_validator(mode="after")
    def _sql_only_for_edit(self) -> "ApprovalDecision":
        if (self.action == "edit") != bool(self.sql and self.sql.strip()):
            raise ValueError("sql is required for 'edit' and not allowed otherwise")
        return self


class AgentState(TypedDict, total=False):
    question: str
    history: str  # bounded render of earlier turns ("" for a first question); untrusted
    task: str  # precise question produced by `understand`
    clarification: str
    schema: str  # rendered schema text (contains untrusted sample values)
    tables: list[str]
    sql: str  # latest untrusted candidate from the LLM
    verdict: Verdict
    # Set on every pass through `estimate` (only with an approval threshold), so never stale:
    cost: float | None  # EXPLAIN total cost of the current verdict; None when EXPLAIN failed
    approval: ApprovalRequest | None  # the request a human must decide on, if over the threshold
    decision: str  # last human decision: approve | reject | edit
    result: QueryResult
    chart: ChartSpec
    error: str  # latest error, fed back to `repair`
    repairs: int
    summary: str
    status: AgentStatus
    attempts: Annotated[list[Attempt], operator.add]
    usages: Annotated[list[Usage], operator.add]


class Understanding(BaseModel):
    answerable: bool
    question: str = Field(description="The question rewritten as precise and self-contained.")
    clarification: str | None = Field(
        default=None, description="One short clarifying question when not answerable."
    )


class SqlDraft(BaseModel):
    sql: str = Field(description="A single PostgreSQL SELECT query.")


class SchemaSource(Protocol):
    async def retrieve(self, question: str) -> RetrievedSchema: ...


class QueryRunner(Protocol):
    @property
    def limits(self) -> ExecutionLimits: ...

    async def execute_async(self, verdict: Verdict) -> QueryResult: ...

    async def explain_async(self, verdict: Verdict) -> CostEstimate: ...


@dataclass(frozen=True)
class AgentDeps:
    llm: LLMProvider
    retriever: SchemaSource
    executor: QueryRunner
    allowed_tables: Collection[str] = ALLOWED_TABLES
    max_repairs: int = MAX_REPAIRS
    # EXPLAIN total cost above which a human must approve; None disables the gate.
    approval_threshold: float | None = None
    # Few-shot examples for SQL generation (T21 ablation); none in production by default.
    examples: Sequence[prompts.Example] = ()


AgentGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


def build_graph(
    deps: AgentDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> AgentGraph:
    """Compile the agent graph with its dependencies bound into the node closures.

    Pausing for approval needs a checkpointer (Postgres in production, in-memory in unit tests).
    """
    if deps.approval_threshold is not None and checkpointer is None:
        raise ValueError("an approval threshold needs a checkpointer to pause and resume runs")

    async def understand(state: AgentState) -> AgentState:
        try:
            out = await complete_structured(
                deps.llm,
                prompts.understand_messages(state["question"], state.get("history", "")),
                Understanding,
            )
        except ProviderError as exc:
            return _error(exc)
        value = out.value
        if not value.answerable:
            return {
                "status": AgentStatus.NEEDS_CLARIFICATION,
                "clarification": value.clarification or "Could you rephrase the question?",
                "usages": out.usages,
            }
        return {"task": value.question or state["question"], "usages": out.usages}

    async def retrieve(state: AgentState) -> AgentState:
        try:
            schema = await deps.retriever.retrieve(state["task"])
        except ProviderError as exc:
            return _error(exc)
        return {"schema": schema.render(), "tables": sorted(schema.table_names)}

    async def generate(state: AgentState) -> AgentState:
        messages = prompts.generate_messages(
            state["task"], state["schema"], state.get("history", ""), deps.examples
        )
        return await _draft(messages, repairs=0)

    async def repair(state: AgentState) -> AgentState:
        messages = prompts.repair_messages(
            state["task"], state["schema"], state["sql"], state["error"]
        )
        return await _draft(messages, repairs=state.get("repairs", 0) + 1)

    async def _draft(messages: list[Message], *, repairs: int) -> AgentState:
        try:
            out = await complete_structured(deps.llm, messages, SqlDraft)
        except ProviderError as exc:
            return _error(exc)
        return {"sql": out.value.sql, "repairs": repairs, "usages": out.usages}

    def validate(state: AgentState) -> AgentState:
        # One row over the executor cap lets the executor report truncation honestly.
        max_rows = deps.executor.limits.max_rows + 1
        verdict = validate_sql(state["sql"], allowed_tables=deps.allowed_tables, max_rows=max_rows)
        if verdict.ok:
            return {"verdict": verdict}
        code = verdict.violation.value if verdict.violation else None
        update: AgentState = {
            "verdict": verdict,
            "error": f"Rejected by the safety validator: {verdict.reason}",
            "attempts": [Attempt(state["sql"], "validation", verdict.reason, code)],
        }
        if state.get("repairs", 0) >= deps.max_repairs:
            update["status"] = AgentStatus.BLOCKED
        return update

    def _db_failure(state: AgentState, sql: str, exc: ExecutionError) -> AgentState:
        update: AgentState = {
            "error": f"Database error ({exc.kind.value}): {exc.message}",
            "attempts": [Attempt(sql, "execution", exc.message, exc.kind.value)],
        }
        if not exc.repairable or state.get("repairs", 0) >= deps.max_repairs:
            update["status"] = AgentStatus.FAILED
        return update

    async def estimate(state: AgentState) -> AgentState:
        verdict = state["verdict"]
        assert verdict.sql is not None and deps.approval_threshold is not None  # noqa: S101
        try:
            cost = await deps.executor.explain_async(verdict)
        except ExecutionError as exc:  # EXPLAIN plans the query, so it catches bad columns too
            return {**_db_failure(state, verdict.sql, exc), "cost": None, "approval": None}
        request = None
        if cost.total_cost > deps.approval_threshold:
            request = ApprovalRequest(verdict.sql, cost.total_cost, deps.approval_threshold)
        return {"cost": cost.total_cost, "approval": request}

    def approve(state: AgentState) -> AgentState:
        # Re-run from the top on resume: `interrupt` returns the human decision the second time.
        # Kept free of side effects before `interrupt` for that reason (EXPLAIN is in `estimate`).
        raw = interrupt(state["approval"])
        decision = ApprovalDecision.model_validate(raw)
        if decision.action == "approve":
            return {"decision": "approve"}
        if decision.action == "reject":
            return {"decision": "reject", "status": AgentStatus.REJECTED}
        # Human-written SQL is as untrusted as the LLM's: same validator, same caps.
        assert decision.sql is not None  # noqa: S101 - enforced by ApprovalDecision
        max_rows = deps.executor.limits.max_rows + 1
        verdict = validate_sql(decision.sql, allowed_tables=deps.allowed_tables, max_rows=max_rows)
        update: AgentState = {"decision": "edit", "sql": decision.sql, "verdict": verdict}
        if not verdict.ok:
            code = verdict.violation.value if verdict.violation else None
            update["error"] = f"Rejected by the safety validator: {verdict.reason}"
            update["attempts"] = [Attempt(decision.sql, "validation", verdict.reason, code)]
            update["status"] = AgentStatus.BLOCKED  # never hand human SQL to the LLM to rewrite
        return update

    async def execute(state: AgentState) -> AgentState:
        verdict = state["verdict"]
        assert verdict.sql is not None  # noqa: S101 - routing only sends passing verdicts here
        try:
            result = await deps.executor.execute_async(verdict)
        except ExecutionError as exc:
            return _db_failure(state, verdict.sql, exc)
        return {"result": result, "attempts": [Attempt(verdict.sql, "ok")]}

    async def chart(state: AgentState) -> AgentState:
        spec, usages = await recommend_chart(state["result"], state["task"], deps.llm)
        return {"chart": spec, "usages": usages}

    async def summarize(state: AgentState) -> AgentState:
        result, sql = state["result"], state["verdict"].sql or ""
        messages = prompts.summarize_messages(
            state["task"], sql, result.columns, result.rows, result.truncated is not None
        )
        try:
            completion = await deps.llm.complete(messages, max_tokens=256)
        except ProviderError:
            # The table is still useful without prose: fall back to a plain count.
            fallback = f"{result.row_count} row(s) returned."
            return {"summary": fallback, "status": AgentStatus.ANSWERED}
        return {
            "summary": completion.text.strip(),
            "status": AgentStatus.ANSWERED,
            "usages": [completion.usage],
        }

    graph = StateGraph(AgentState)
    graph.add_node("understand", understand)
    graph.add_node("retrieve", retrieve)
    graph.add_node("generate", generate)
    graph.add_node("validate", validate)
    graph.add_node("estimate", estimate)
    graph.add_node("approve", approve)
    graph.add_node("execute", execute)
    graph.add_node("repair", repair)
    graph.add_node("chart", chart)
    graph.add_node("summarize", summarize)

    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", _unless_done("retrieve"))
    graph.add_conditional_edges("retrieve", _unless_done("generate"))
    graph.add_conditional_edges("generate", _unless_done("validate"))
    graph.add_conditional_edges("repair", _unless_done("validate"))
    gated = deps.approval_threshold is not None
    graph.add_conditional_edges("validate", _after_validate(gated))
    graph.add_conditional_edges("estimate", _after_estimate)
    graph.add_conditional_edges("approve", _unless_done("execute"))
    graph.add_conditional_edges("execute", _after_execute)
    graph.add_edge("chart", "summarize")
    graph.add_edge("summarize", END)
    return graph.compile(checkpointer=checkpointer)


async def run_agent(
    graph: AgentGraph,
    question: str,
    *,
    thread_id: str | None = None,
    history: Sequence[Turn] = (),
) -> AgentState:
    """Run one question until it ends or pauses for approval; return the state.

    `history` holds earlier turns of the conversation (oldest first) for follow-up questions;
    only a bounded render of the latest ones reaches the prompts. A paused run has `status`
    AWAITING_APPROVAL and `approval` set; resume it by `thread_id`.
    """
    start: AgentState = {"question": question, "history": render_history(history), "repairs": 0}
    final = await graph.ainvoke(start, _config(thread_id) if thread_id else None)
    return _outcome(final)


async def resume_agent(graph: AgentGraph, thread_id: str, decision: ApprovalDecision) -> AgentState:
    """Resume a run paused for approval with a human decision."""
    config = _config(thread_id)
    snapshot = await graph.aget_state(config)
    if not snapshot.interrupts:
        raise ValueError(f"run {thread_id!r} is not waiting for approval")
    final = await graph.ainvoke(Command(resume=decision.model_dump()), config)
    return _outcome(final)


async def stream_agent(
    graph: AgentGraph,
    question: str,
    *,
    thread_id: str,
    history: Sequence[Turn] = (),
    metadata: Mapping[str, str] | None = None,
) -> AsyncIterator[tuple[str, AgentState]]:
    """Like `run_agent`, but yield `(node, update)` after each node as the run progresses.

    `metadata` is stored with the run's checkpoints (e.g. its owner). The final or paused state is
    read afterwards with `get_run_state` (a checkpointer is required).
    """
    start: AgentState = {"question": question, "history": render_history(history), "repairs": 0}
    async for step in _stream(graph, start, _config(thread_id, metadata)):
        yield step


async def stream_resume(
    graph: AgentGraph,
    thread_id: str,
    decision: ApprovalDecision,
    *,
    metadata: Mapping[str, str] | None = None,
) -> AsyncIterator[tuple[str, AgentState]]:
    """Like `resume_agent`, but yield `(node, update)` after each node.

    Checkpoint metadata is per invocation: pass it again so later checkpoints keep it.
    """
    if not (await graph.aget_state(_config(thread_id))).interrupts:
        raise ValueError(f"run {thread_id!r} is not waiting for approval")
    config = _config(thread_id, metadata)
    async for step in _stream(graph, Command(resume=decision.model_dump()), config):
        yield step


async def get_run_state(graph: AgentGraph, thread_id: str) -> tuple[AgentState, dict[str, Any]]:
    """The latest state of a run (AWAITING_APPROVAL while paused) and its checkpoint metadata."""
    snapshot = await graph.aget_state(_config(thread_id))
    state = cast(AgentState, dict(snapshot.values))
    if "status" in state:  # the Postgres saver stores str values as JSON: revive the enum
        state["status"] = AgentStatus(state["status"])
    if snapshot.interrupts:
        state["status"] = AgentStatus.AWAITING_APPROVAL
    return state, dict(snapshot.metadata or {})


async def _stream(
    graph: AgentGraph, start: AgentState | Command[Any], config: RunnableConfig
) -> AsyncIterator[tuple[str, AgentState]]:
    async for chunk in graph.astream(start, config, stream_mode="updates"):
        for node, update in chunk.items():
            if node != "__interrupt__":  # the pause itself shows in `get_run_state`
                yield node, cast(AgentState, update or {})


def _config(thread_id: str, metadata: Mapping[str, str] | None = None) -> RunnableConfig:
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    if metadata:
        config["metadata"] = dict(metadata)
    return config


def _outcome(final: dict[str, Any]) -> AgentState:
    state = cast(AgentState, {k: v for k, v in final.items() if k != "__interrupt__"})
    if "__interrupt__" in final:
        state["status"] = AgentStatus.AWAITING_APPROVAL
    return state


def _error(exc: ProviderError) -> AgentState:
    return {"status": AgentStatus.ERROR, "error": str(exc)}


def _unless_done(next_node: str) -> Any:
    def route(state: AgentState) -> str:
        return END if "status" in state else next_node

    return route


def _after_validate(gated: bool) -> Any:
    def route(state: AgentState) -> str:
        if "status" in state:
            return END
        if not state["verdict"].ok:
            return "repair"
        return "estimate" if gated else "execute"

    return route


def _after_estimate(state: AgentState) -> str:
    if "status" in state:
        return END
    if state["cost"] is None:
        return "repair"
    return "approve" if state["approval"] is not None else "execute"


def _after_execute(state: AgentState) -> str:
    if "status" in state:
        return END
    return "chart" if "result" in state else "repair"
