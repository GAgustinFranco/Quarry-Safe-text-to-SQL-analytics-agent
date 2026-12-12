"""Typed stream events: what a client sees while an agent run progresses (SSE, see `runs.py`).

Each event carries a `type` discriminator and a `seq` number (1, 2, ... per stream), so clients
can check the order. A stream is: `run_started`, one event per graph node that ran (`understood`,
`schema_retrieved`, `sql_generated`, `sql_validated`, `cost_estimated`, `approval_decided`,
`query_executed`, `chart_recommended`, `summarized`), then the end:

- `approval_required` + `done` (status `awaiting_approval`) when a costly query needs a human;
- `error` + `done` (status `error`) when a provider failed;
- `done` for every other outcome (answered, needs_clarification, blocked, failed, rejected);
- `error` alone when the server failed unexpectedly (no `done`: the outcome is unknown).

Payloads only hold what the UI shows: never prompts, schema text with sample values, or secrets.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from quarry_api.agent.chart import ChartSpec
from quarry_api.agent.graph import AgentState, AgentStatus


class _Event(BaseModel):
    seq: int = Field(default=0, description="Position in the stream, from 1.")


class RunStarted(_Event):
    type: Literal["run_started"] = "run_started"
    run_id: str
    conversation_id: str | None = None


class Understood(_Event):
    type: Literal["understood"] = "understood"
    answerable: bool
    task: str | None = Field(default=None, description="The question made precise.")
    clarification: str | None = None


class SchemaRetrieved(_Event):
    type: Literal["schema_retrieved"] = "schema_retrieved"
    tables: list[str]


class SqlGenerated(_Event):
    type: Literal["sql_generated"] = "sql_generated"
    sql: str
    repair: int = Field(description="0 for the first draft, n for the n-th repair.")


class SqlValidated(_Event):
    type: Literal["sql_validated"] = "sql_validated"
    ok: bool
    sql: str | None = Field(default=None, description="Normalized SQL when ok (LIMIT enforced).")
    reason: str
    code: str | None = None


class CostEstimated(_Event):
    type: Literal["cost_estimated"] = "cost_estimated"
    cost: float | None = Field(description="EXPLAIN total cost; null when EXPLAIN failed.")
    needs_approval: bool
    error: str | None = None


class ApprovalDecided(_Event):
    type: Literal["approval_decided"] = "approval_decided"
    decision: Literal["approve", "reject", "edit"]
    sql: str | None = Field(default=None, description="The edited SQL, for an edit.")


class QueryExecuted(_Event):
    type: Literal["query_executed"] = "query_executed"
    ok: bool
    columns: list[str] = Field(default_factory=list)
    row_count: int | None = None
    truncated: str | None = None
    error: str | None = None
    code: str | None = None


class ChartRecommended(_Event):
    type: Literal["chart_recommended"] = "chart_recommended"
    chart: ChartSpec


class Summarized(_Event):
    type: Literal["summarized"] = "summarized"
    summary: str


class ApprovalRequired(_Event):
    type: Literal["approval_required"] = "approval_required"
    run_id: str
    sql: str
    cost: float
    threshold: float


class RunError(_Event):
    type: Literal["error"] = "error"
    code: Literal["provider_error", "internal_error"]
    message: str


class Done(_Event):
    type: Literal["done"] = "done"
    run_id: str
    status: AgentStatus
    summary: str | None = None
    clarification: str | None = None
    sql: str | None = None
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int | None = None
    truncated: str | None = None
    chart: ChartSpec | None = None
    error: str | None = Field(default=None, description="Why the run failed or was blocked.")


AgentEvent = Annotated[
    RunStarted
    | Understood
    | SchemaRetrieved
    | SqlGenerated
    | SqlValidated
    | CostEstimated
    | ApprovalDecided
    | QueryExecuted
    | ChartRecommended
    | Summarized
    | ApprovalRequired
    | RunError
    | Done,
    Field(discriminator="type"),
]


def step_event(node: str, update: AgentState) -> AgentEvent | None:
    """The event for one node's state update (None when there is nothing to show)."""
    if update.get("status") is AgentStatus.ERROR:
        return RunError(code="provider_error", message=update.get("error", "Provider failed."))
    if node == "understand":
        clarification = update.get("clarification")
        return Understood(
            answerable=clarification is None, task=update.get("task"), clarification=clarification
        )
    if node == "retrieve":
        return SchemaRetrieved(tables=update.get("tables", []))
    if node in ("generate", "repair") and "sql" in update:
        return SqlGenerated(sql=update["sql"], repair=update.get("repairs", 0))
    if node == "validate":
        verdict = update["verdict"]
        code = verdict.violation.value if verdict.violation else None
        return SqlValidated(ok=verdict.ok, sql=verdict.sql, reason=verdict.reason, code=code)
    if node == "estimate":
        cost = update.get("cost")
        error = update.get("error") if cost is None else None
        return CostEstimated(
            cost=cost, needs_approval=update.get("approval") is not None, error=error
        )
    if node == "approve" and "decision" in update:
        decision = update["decision"]
        sql = update.get("sql") if decision == "edit" else None
        return ApprovalDecided(decision=decision, sql=sql)  # type: ignore[arg-type]
    if node == "execute":
        if "result" in update:
            result = update["result"]
            return QueryExecuted(
                ok=True,
                columns=list(result.columns),
                row_count=result.row_count,
                truncated=result.truncated.value if result.truncated else None,
            )
        failed = update.get("attempts", [])
        last = failed[-1] if failed else None
        return QueryExecuted(
            ok=False, error=last.error if last else None, code=last.code if last else None
        )
    if node == "chart" and "chart" in update:
        return ChartRecommended(chart=update["chart"])
    if node == "summarize" and "summary" in update:
        return Summarized(summary=update["summary"])
    return None


def final_events(run_id: str, state: AgentState) -> list[AgentEvent]:
    """The closing events for a run's final (or paused) state."""
    status = state.get("status", AgentStatus.ERROR)
    events: list[AgentEvent] = []
    approval = state.get("approval")
    if status is AgentStatus.AWAITING_APPROVAL and approval is not None:
        events.append(
            ApprovalRequired(
                run_id=run_id, sql=approval.sql, cost=approval.cost, threshold=approval.threshold
            )
        )
    result = state.get("result") if status is AgentStatus.ANSWERED else None
    verdict = state.get("verdict")
    failed = status in (AgentStatus.BLOCKED, AgentStatus.FAILED, AgentStatus.ERROR)
    events.append(
        Done(
            run_id=run_id,
            status=status,
            summary=state.get("summary"),
            clarification=state.get("clarification"),
            sql=verdict.sql if verdict and verdict.sql else state.get("sql"),
            columns=list(result.columns) if result else [],
            rows=[list(row) for row in result.rows] if result else [],
            row_count=result.row_count if result else None,
            truncated=result.truncated.value if result and result.truncated else None,
            chart=state.get("chart") if result else None,
            error=state.get("error") if failed else None,
        )
    )
    return events
