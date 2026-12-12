"""Audit log: one row per agent request (a question or an approval decision), blocked ones included.

`audited_run` wraps `run_agent` / `resume_agent`: it times the call and writes the row in `finally`,
so a run that is blocked, fails or raises is recorded too. Streamed runs use `audit_scope` (which
`audited_run` is built on) and set the final state once the stream ends; a client that disconnects
mid-stream is recorded as an error. Each row is committed in its own session, so rolling back the
request's transaction never drops it.

Stored: who asked (user id, auth method, request id), the question, the final SQL, the status, the
blocked reason or error, the EXPLAIN cost estimate, the approver and decision, latency and LLM
token totals. Never stored: credentials, prompts, result rows or summaries.
"""

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import anyio
from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from quarry_api.agent.graph import AgentState, AgentStatus
from quarry_api.auth.store import Principal
from quarry_api.catalog.models import Base
from quarry_api.logging_config import request_id_var

_MAX_TEXT = 4_000
_MAX_SQL = 10_000


class AuditEntry(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(64))
    # SET NULL keeps the trail when a user is deleted.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    auth_method: Mapped[str | None] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(16))  # question | approval
    run_id: Mapped[str | None] = mapped_column(String(64))  # agent thread id
    question: Mapped[str | None] = mapped_column(Text)
    sql: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32))
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    cost_estimate: Mapped[float | None] = mapped_column(Float)
    approver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    decision: Mapped[str | None] = mapped_column(String(16))
    latency_ms: Mapped[float] = mapped_column(Float)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    llm_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)


@dataclass(frozen=True)
class AuditContext:
    """Who made the request and what it was about (known before the run starts)."""

    principal: Principal
    action: Literal["question", "approval"]
    run_id: str | None = None
    question: str | None = None  # for approvals, taken from the resumed state


def entry_from_state(
    ctx: AuditContext,
    state: AgentState | None,
    latency_ms: float,
    *,
    exc: BaseException | None = None,
) -> AuditEntry:
    """Build the audit row of one request from its final (or paused) agent state."""
    state = state or {}
    usages = state.get("usages", [])
    status = state.get("status")
    is_approval = ctx.action == "approval"
    verdict = state.get("verdict")
    return AuditEntry(
        request_id=request_id_var.get(),
        user_id=ctx.principal.user_id,
        auth_method=ctx.principal.method,
        action=ctx.action,
        run_id=ctx.run_id,
        question=_clip(ctx.question or state.get("question"), _MAX_TEXT),
        # The validated SQL when there is one, else the last (possibly rejected) candidate.
        sql=_clip(verdict.sql if verdict and verdict.sql else state.get("sql"), _MAX_SQL),
        status="error" if exc is not None else str(status or "unknown"),
        blocked_reason=_blocked_reason(state) if status is AgentStatus.BLOCKED else None,
        error=_error(state, exc),
        cost_estimate=state.get("cost"),
        approver_id=ctx.principal.user_id if is_approval else None,
        decision=state.get("decision") if is_approval else None,
        latency_ms=round(latency_ms, 2),
        llm_calls=len(usages),
        input_tokens=sum(u.input_tokens for u in usages),
        output_tokens=sum(u.output_tokens for u in usages),
        llm_cost_usd=sum(u.cost_usd for u in usages),
    )


class AuditLog:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def write(self, entry: AuditEntry) -> None:
        async with self._sessionmaker() as session:
            session.add(entry)
            await session.commit()


@dataclass
class AuditScope:
    """Holds the run's final (or paused) state until the scope closes; set it when known.

    `failure` records an error the caller handled itself (e.g. reported to a stream client).
    """

    state: AgentState | None = None
    failure: BaseException | None = None


@asynccontextmanager
async def audit_scope(log: AuditLog, ctx: AuditContext) -> AsyncIterator[AuditScope]:
    """Time the block and write one audit row when it exits, whatever the outcome."""
    start = time.perf_counter()
    scope = AuditScope()
    failure: BaseException | None = None
    try:
        yield scope
    except BaseException as exc:
        failure = exc
        raise
    finally:
        elapsed = (time.perf_counter() - start) * 1000
        entry = entry_from_state(ctx, scope.state, elapsed, exc=failure or scope.failure)
        # Shielded: a cancelled request (client gone) must still leave its audit row.
        with anyio.CancelScope(shield=True):
            await log.write(entry)


async def audited_run(
    log: AuditLog, ctx: AuditContext, run: Callable[[], Awaitable[AgentState]]
) -> AgentState:
    """Await `run` and write its audit row, whatever the outcome; exceptions propagate."""
    async with audit_scope(log, ctx) as scope:
        scope.state = await run()
        return scope.state


def _blocked_reason(state: AgentState) -> str | None:
    rejected = [a for a in state.get("attempts", []) if a.stage == "validation"]
    if not rejected:
        return None
    last = rejected[-1]
    return _clip(f"{last.code}: {last.error}" if last.code else last.error, _MAX_TEXT)


def _error(state: AgentState, exc: BaseException | None) -> str | None:
    if exc is not None:
        # The type only: exception messages can embed connection strings or provider responses.
        return type(exc).__name__
    if state.get("status") in (AgentStatus.FAILED, AgentStatus.ERROR):
        return _clip(state.get("error"), _MAX_TEXT)
    return None


def _clip(text: str | None, limit: int) -> str | None:
    return text if text is None or len(text) <= limit else text[: limit - 1] + "…"
