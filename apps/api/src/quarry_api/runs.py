"""Agent run endpoints: ask a question, or decide on a paused run, streaming each step over SSE.

`POST /runs` starts a run (the run id is the LangGraph thread id) and `POST /runs/{id}/approval`
resumes one paused for approval. Both stream typed events (`agent/events.py`), documented in
OpenAPI as the `text/event-stream` item schema. Both are protected, check that the conversation or
run belongs to the caller (others get 404, like a missing one) before the stream starts, and write
one audit row when the stream ends, whatever the outcome.

The production graph (configured LLM, stored schema catalog, read-only executor, Postgres
checkpointer) is built on the first run and reused; tests override `get_graph`. It is never built
on an analytics role that fails the read-only check, demo or bring-your-own (fail closed).
"""

import asyncio
import itertools
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from quarry_api.agent import (
    AgentDeps,
    AgentState,
    AgentStatus,
    ApprovalDecision,
    Turn,
    build_graph,
    get_run_state,
    stream_agent,
    stream_resume,
    turn_from_state,
)
from quarry_api.agent.checkpoint import postgres_checkpointer
from quarry_api.agent.events import AgentEvent, RunError, RunStarted, final_events, step_event
from quarry_api.agent.graph import AgentGraph
from quarry_api.analytics.datasource import (
    DataSourceInfo,
    UnsafeDataSource,
    ensure_read_only,
    inspect_datasource_async,
)
from quarry_api.audit import AuditContext, AuditEntry, AuditLog, AuditScope, audit_scope
from quarry_api.auth.routes import CurrentPrincipal
from quarry_api.auth.store import Principal
from quarry_api.catalog.retrieval import SchemaRetriever, load_catalog
from quarry_api.config import Settings
from quarry_api.conversations import ConversationNotFound, ConversationStore
from quarry_api.db import get_session
from quarry_api.logging_config import request_id_var
from quarry_api.providers.factory import create_embedder, create_http_client, create_llm
from quarry_api.ratelimit import get_rate_limits, too_many_requests
from quarry_api.sql.executor import SafeExecutor

logger = logging.getLogger(__name__)

Steps = AsyncIterator[tuple[str, AgentState]]


class AgentRuntime:
    """Builds the production agent graph once, on first use, and owns its resources."""

    def __init__(self, settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]):
        self._settings = settings
        self._sessionmaker = sessionmaker
        self._lock = asyncio.Lock()
        self._stack = AsyncExitStack()
        self._graph: AgentGraph | None = None
        self._datasource: DataSourceInfo | None = None

    async def datasource(self) -> DataSourceInfo:
        """The analytics source and its read-only report, checked once and cached."""
        if self._datasource is None:
            self._datasource = await inspect_datasource_async(self._settings)
        return self._datasource

    async def graph(self) -> AgentGraph:
        async with self._lock:
            if self._graph is None:
                try:
                    self._graph = await self._build()
                except BaseException:
                    await self.aclose()  # release what was opened; the next request retries
                    raise
            return self._graph

    async def _build(self) -> AgentGraph:
        settings = self._settings
        source = await self.datasource()
        ensure_read_only(source)
        client = await self._stack.enter_async_context(create_http_client(settings))
        embedder = create_embedder(settings, client)
        async with self._sessionmaker() as session:
            catalog = await load_catalog(session, embedder.model)
        checkpointer = await self._stack.enter_async_context(
            postgres_checkpointer(settings.app_db_conninfo())
        )
        deps = AgentDeps(
            llm=create_llm(settings, client),
            retriever=SchemaRetriever(catalog, embedder),
            executor=SafeExecutor.from_settings(settings),
            allowed_tables=source.allowed_tables,
            approval_threshold=settings.approval_cost_threshold,
        )
        return build_graph(deps, checkpointer)

    async def aclose(self) -> None:
        self._graph = None
        self._datasource = None  # re-checked on the next build (e.g. after fixing grants)
        await self._stack.aclose()
        self._stack = AsyncExitStack()


async def get_graph(request: Request) -> AgentGraph:
    runtime: AgentRuntime = request.app.state.agent
    try:
        return await runtime.graph()
    except UnsafeDataSource:
        logger.exception("analytics role failed the read-only check")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent disabled: the analytics database role is not read-only",
        ) from None
    except Exception:
        logger.exception("agent graph could not be built")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="Agent unavailable"
        ) from None


def get_audit_log(request: Request) -> AuditLog:
    return AuditLog(request.app.state.sessionmaker)


Session = Annotated[AsyncSession, Depends(get_session)]
Graph = Annotated[AgentGraph, Depends(get_graph)]
Audit = Annotated[AuditLog, Depends(get_audit_log)]


class RunRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2_000)
    conversation_id: uuid.UUID | None = Field(
        default=None, description="Continue this conversation (follow-up questions)."
    )


@dataclass(frozen=True)
class PausedRun:
    run_id: str
    state: AgentState
    metadata: dict[str, str]


async def conversation_history(
    body: RunRequest, principal: CurrentPrincipal, session: Session
) -> list[Turn]:
    """The caller's conversation history (checked before the stream starts, so 404 is possible)."""
    if body.conversation_id is None:
        return []
    try:
        return await ConversationStore(session).history(
            body.conversation_id, user_id=principal.user_id
        )
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Conversation not found") from None


async def paused_run(run_id: str, principal: CurrentPrincipal, graph: Graph) -> PausedRun:
    """A run of the caller's that waits for approval; another user's run is a 404."""
    state, metadata = await get_run_state(graph, run_id)
    if metadata.get("user_id") != str(principal.user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Run not found")
    if state.get("status") is not AgentStatus.AWAITING_APPROVAL:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Run is not waiting for approval")
    owned = {k: str(v) for k, v in metadata.items() if k in ("user_id", "conversation_id")}
    return PausedRun(run_id, state, owned)


async def limit_runs(request: Request, principal: CurrentPrincipal, audit_log: Audit) -> None:
    """Throttle runs (questions and approvals share a budget) per user; blocked ones are audited.

    A route dependency, so it runs before the graph is built or the body's conversation is read.
    """
    limiter = get_rate_limits(request).runs
    if limiter is None:
        return
    retry_after = limiter.hit(str(principal.user_id))
    if not retry_after:
        return
    run_id = request.path_params.get("run_id")
    await audit_log.write(
        AuditEntry(
            request_id=request_id_var.get(),
            user_id=principal.user_id,
            auth_method=principal.method,
            action="approval" if run_id else "question",
            run_id=run_id,
            status="rate_limited",
            latency_ms=0.0,
        )
    )
    raise too_many_requests(retry_after)


router = APIRouter(prefix="/runs", tags=["runs"], dependencies=[Depends(limit_runs)])


@router.post("", response_class=EventSourceResponse)
async def ask(
    body: RunRequest,
    principal: CurrentPrincipal,
    session: Session,
    graph: Graph,
    audit_log: Audit,
    history: Annotated[list[Turn], Depends(conversation_history)],
) -> AsyncIterator[AgentEvent]:
    """Run a question and stream every agent step; ends with `done` (or `error`)."""
    run_id = str(uuid.uuid4())
    conversation_id = str(body.conversation_id) if body.conversation_id else None
    metadata = {"user_id": str(principal.user_id)}
    if conversation_id:
        metadata["conversation_id"] = conversation_id
    ctx = AuditContext(principal, "question", run_id=run_id, question=body.question)
    steps = stream_agent(graph, body.question, thread_id=run_id, history=history, metadata=metadata)
    seq = itertools.count(1)
    async with audit_scope(audit_log, ctx) as audit:
        yield _numbered(RunStarted(run_id=run_id, conversation_id=conversation_id), seq)
        save = _turn_saver(session, principal, conversation_id)
        async for event in _run_events(graph, run_id, steps, audit, save):
            yield _numbered(event, seq)


@router.post("/{run_id}/approval", response_class=EventSourceResponse)
async def decide(
    decision: ApprovalDecision,
    principal: CurrentPrincipal,
    session: Session,
    graph: Graph,
    audit_log: Audit,
    run: Annotated[PausedRun, Depends(paused_run)],
) -> AsyncIterator[AgentEvent]:
    """Approve, reject or edit a paused run and stream the rest of it."""
    question = run.state.get("question")
    ctx = AuditContext(principal, "approval", run_id=run.run_id, question=question)
    steps = stream_resume(graph, run.run_id, decision, metadata=run.metadata)
    conversation_id = run.metadata.get("conversation_id")
    seq = itertools.count(1)
    async with audit_scope(audit_log, ctx) as audit:
        yield _numbered(RunStarted(run_id=run.run_id, conversation_id=conversation_id), seq)
        save = _turn_saver(session, principal, conversation_id)
        async for event in _run_events(graph, run.run_id, steps, audit, save):
            yield _numbered(event, seq)


async def _run_events(
    graph: AgentGraph,
    run_id: str,
    steps: Steps,
    audit: AuditScope,
    save: Callable[[AgentState], Awaitable[None]],
) -> AsyncIterator[AgentEvent]:
    try:
        async for node, update in steps:
            event = step_event(node, update)
            if event is not None:
                yield event
        state, _ = await get_run_state(graph, run_id)
        audit.state = state
        await save(state)
    except Exception as exc:  # report and audit; the HTTP stream itself ends cleanly
        logger.exception("agent run failed", extra={"run_id": run_id})
        audit.failure = exc
        yield RunError(code="internal_error", message="The run failed unexpectedly.")
        return
    for event in final_events(run_id, state):
        yield event


def _turn_saver(
    session: AsyncSession, principal: Principal, conversation_id: str | None
) -> Callable[[AgentState], Awaitable[None]]:
    async def save(state: AgentState) -> None:
        turn = turn_from_state(state)
        if conversation_id is None or turn is None:
            return
        try:
            await ConversationStore(session).append(
                uuid.UUID(conversation_id), turn, user_id=principal.user_id
            )
        except ConversationNotFound:  # deleted while the run was paused: nothing to extend
            return
        await session.commit()

    return save


def _numbered(event: AgentEvent, seq: "itertools.count[int]") -> AgentEvent:
    event.seq = next(seq)
    return event
