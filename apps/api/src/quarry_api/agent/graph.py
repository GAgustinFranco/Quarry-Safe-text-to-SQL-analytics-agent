"""The text-to-SQL agent as a LangGraph state machine.

understand -> retrieve -> generate -> validate -> execute -> summarize
                                        ^   |        |
                                        |   v        v
                                        +-- repair <-+   (at most `max_repairs` times)

Every LLM call goes through our provider layer (`complete_structured` / `LLMProvider.complete`).
Only a passing validator `Verdict` reaches the executor, and it runs `verdict.sql`, never the raw
LLM string. Nodes return partial state updates; `attempts` and `usages` accumulate via reducers.
"""

import operator
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Literal, Protocol, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, Field

from quarry_api.agent import prompts
from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.catalog.retrieval import RetrievedSchema
from quarry_api.providers.base import LLMProvider, Message, ProviderError, Usage
from quarry_api.providers.structured import complete_structured
from quarry_api.sql.executor import ExecutionError, ExecutionLimits, QueryResult
from quarry_api.sql.validator import Verdict, validate_sql

MAX_REPAIRS = 3


class AgentStatus(StrEnum):
    """Terminal outcome of a run (absent while the run is in progress)."""

    ANSWERED = "answered"
    NEEDS_CLARIFICATION = "needs_clarification"
    BLOCKED = "blocked"  # validator kept rejecting the SQL after every repair
    FAILED = "failed"  # execution error that is not repairable, or repairs exhausted
    ERROR = "error"  # provider/infrastructure failure


@dataclass(frozen=True)
class Attempt:
    """One SQL candidate and what happened to it (for streaming and the audit log)."""

    sql: str
    stage: Literal["validation", "execution", "ok"]
    error: str | None = None
    code: str | None = None  # Violation or ErrorKind value


class AgentState(TypedDict, total=False):
    question: str
    task: str  # precise question produced by `understand`
    clarification: str
    schema: str  # rendered schema text (contains untrusted sample values)
    tables: list[str]
    sql: str  # latest untrusted candidate from the LLM
    verdict: Verdict
    result: QueryResult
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


@dataclass(frozen=True)
class AgentDeps:
    llm: LLMProvider
    retriever: SchemaSource
    executor: QueryRunner
    allowed_tables: Collection[str] = ALLOWED_TABLES
    max_repairs: int = MAX_REPAIRS


def build_graph(deps: AgentDeps) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    """Compile the agent graph with its dependencies bound into the node closures."""

    async def understand(state: AgentState) -> AgentState:
        try:
            out = await complete_structured(
                deps.llm, prompts.understand_messages(state["question"]), Understanding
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
        messages = prompts.generate_messages(state["task"], state["schema"])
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

    async def execute(state: AgentState) -> AgentState:
        verdict = state["verdict"]
        assert verdict.sql is not None  # noqa: S101 - routing only sends passing verdicts here
        try:
            result = await deps.executor.execute_async(verdict)
        except ExecutionError as exc:
            update: AgentState = {
                "error": f"Database error ({exc.kind.value}): {exc.message}",
                "attempts": [Attempt(verdict.sql, "execution", exc.message, exc.kind.value)],
            }
            if not exc.repairable or state.get("repairs", 0) >= deps.max_repairs:
                update["status"] = AgentStatus.FAILED
            return update
        return {"result": result, "attempts": [Attempt(verdict.sql, "ok")]}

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
    graph.add_node("execute", execute)
    graph.add_node("repair", repair)
    graph.add_node("summarize", summarize)

    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", _unless_done("retrieve"))
    graph.add_conditional_edges("retrieve", _unless_done("generate"))
    graph.add_conditional_edges("generate", _unless_done("validate"))
    graph.add_conditional_edges("repair", _unless_done("validate"))
    graph.add_conditional_edges("validate", _after_validate)
    graph.add_conditional_edges("execute", _after_execute)
    graph.add_edge("summarize", END)
    return graph.compile()


async def run_agent(
    graph: CompiledStateGraph[AgentState, None, AgentState, AgentState], question: str
) -> AgentState:
    """Run one question to a terminal state and return the final state."""
    final = await graph.ainvoke({"question": question, "repairs": 0})
    return cast(AgentState, final)


def _error(exc: ProviderError) -> AgentState:
    return {"status": AgentStatus.ERROR, "error": str(exc)}


def _unless_done(next_node: str) -> Any:
    def route(state: AgentState) -> str:
        return END if "status" in state else next_node

    return route


def _after_validate(state: AgentState) -> str:
    if "status" in state:
        return END
    return "execute" if state["verdict"].ok else "repair"


def _after_execute(state: AgentState) -> str:
    if "status" in state:
        return END
    return "summarize" if "result" in state else "repair"
