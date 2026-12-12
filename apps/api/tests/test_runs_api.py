"""Streaming run API (SSE): ordered typed events, errors, approval, ownership and audit.

The graph runs with the fake LLM, a scripted executor and an in-memory checkpointer; auth and the
audit log are overridden, so only the last test needs the app DB.
"""

import json
import uuid
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from catalog_fixtures import SNAPSHOT
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from test_agent_graph import GOOD_SQL, OK_RESULT, ScriptedExecutor, draft, understood

from quarry_api.agent import AgentDeps, build_graph
from quarry_api.agent.checkpoint import make_serializer
from quarry_api.agent.graph import AgentGraph
from quarry_api.audit import AuditEntry, AuditLog
from quarry_api.auth.routes import get_principal
from quarry_api.auth.store import AuthStore, Principal
from quarry_api.catalog.retrieval import SchemaRetriever, build_catalog
from quarry_api.config import Settings
from quarry_api.conversations import ConversationStore
from quarry_api.db import get_session
from quarry_api.main import create_app
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.runs import get_audit_log, get_graph
from quarry_api.sql.executor import QueryResult

THRESHOLD = 1_000.0
ANA = Principal(uuid.uuid4(), "ana@example.com", "jwt")
BOB = Principal(uuid.uuid4(), "bob@example.com", "jwt")


class RecordingAuditLog(AuditLog):
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class Harness:
    def __init__(self, app: FastAPI, client: AsyncClient, audit: RecordingAuditLog) -> None:
        self.app, self.client, self.audit = app, client, audit
        self.principal = ANA

    async def use_graph(
        self,
        script: list[str],
        costs: Sequence[float] = (),
        outcomes: Sequence[QueryResult] = (OK_RESULT,),
    ) -> None:
        embedder = FakeEmbedder()
        retriever = SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder)
        deps = AgentDeps(
            llm=FakeLLM(script),
            retriever=retriever,
            executor=ScriptedExecutor(outcomes, costs),
            approval_threshold=THRESHOLD,
        )
        graph = build_graph(deps, InMemorySaver(serde=make_serializer()))

        async def override() -> AgentGraph:
            return graph

        self.app.dependency_overrides[get_graph] = override

    async def stream(self, path: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        response = await self.client.post(path, json=body)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        return parse_sse(response.text)


def parse_sse(text: str) -> list[dict[str, Any]]:
    events = []
    for block in text.split("\n\n"):
        data = [line[6:] for line in block.splitlines() if line.startswith("data: ")]
        if data:
            events.append(json.loads("\n".join(data)))
    return events


def types(events: list[dict[str, Any]]) -> list[str]:
    return [e["type"] for e in events]


@pytest.fixture
async def h(settings: Settings) -> AsyncIterator[Harness]:
    app = create_app(settings)
    audit = RecordingAuditLog()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        harness = Harness(app, client, audit)
        app.dependency_overrides[get_principal] = lambda: harness.principal
        app.dependency_overrides[get_audit_log] = lambda: audit
        yield harness


async def test_answered_run_streams_every_step_in_order(h: Harness) -> None:
    await h.use_graph([understood(), draft(GOOD_SQL), "We have 42 customers."], costs=[12.5])

    events = await h.stream("/runs", {"question": "how many customers?"})

    assert types(events) == [
        "run_started",
        "understood",
        "schema_retrieved",
        "sql_generated",
        "sql_validated",
        "cost_estimated",
        "query_executed",
        "chart_recommended",
        "summarized",
        "done",
    ]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    run_id = events[0]["run_id"]
    assert events[4]["ok"] is True and "LIMIT" in events[4]["sql"]
    assert events[5] == {**events[5], "cost": 12.5, "needs_approval": False}
    done = events[-1]
    assert done["run_id"] == run_id and done["status"] == "answered"
    assert done["columns"] == ["customers"] and done["rows"] == [[42]]
    assert done["summary"] == "We have 42 customers." and done["chart"]["type"] == "single_value"
    (entry,) = h.audit.entries
    assert (entry.action, entry.run_id, entry.status) == ("question", run_id, "answered")
    assert entry.user_id == ANA.user_id


async def test_rejected_sql_streams_repairs_then_blocked(h: Harness) -> None:
    unsafe = draft("DELETE FROM customers")
    await h.use_graph([understood(), unsafe, unsafe, unsafe, unsafe])

    events = await h.stream("/runs", {"question": "delete everything"})

    validated = [e for e in events if e["type"] == "sql_validated"]
    assert [e["repair"] for e in events if e["type"] == "sql_generated"] == [0, 1, 2, 3]
    assert len(validated) == 4 and not any(e["ok"] for e in validated)
    assert validated[0]["code"] is not None
    assert events[-1]["status"] == "blocked" and events[-1]["error"]
    assert h.audit.entries[0].status == "blocked"


async def test_provider_failure_streams_an_error_then_done(h: Harness) -> None:
    await h.use_graph([])  # the fake LLM raises ProviderError on its first call

    events = await h.stream("/runs", {"question": "how many customers?"})

    assert types(events) == ["run_started", "error", "done"]
    assert events[1]["code"] == "provider_error" and events[2]["status"] == "error"
    assert h.audit.entries[0].status == "error"


async def test_unexpected_failure_ends_the_stream_with_an_internal_error(h: Harness) -> None:
    await h.use_graph([understood(), draft(GOOD_SQL)], outcomes=[])  # executor raises IndexError

    events = await h.stream("/runs", {"question": "how many customers?"})

    assert types(events)[-1] == "error" and "done" not in types(events)
    assert events[-1] == {**events[-1], "code": "internal_error"}
    assert "IndexError" not in json.dumps(events)  # no internals leak to the client
    (entry,) = h.audit.entries
    assert entry.status == "error" and entry.error == "IndexError"


async def test_costly_query_asks_for_approval_and_resumes_on_approve(h: Harness) -> None:
    await h.use_graph([understood(), draft(GOOD_SQL), "42."], costs=[50_000.0])

    first = await h.stream("/runs", {"question": "how many customers?"})
    run_id = first[0]["run_id"]
    second = await h.stream(f"/runs/{run_id}/approval", {"action": "approve"})

    assert types(first)[-3:] == ["cost_estimated", "approval_required", "done"]
    assert first[-2] == {**first[-2], "run_id": run_id, "cost": 50_000.0, "threshold": THRESHOLD}
    assert first[-1]["status"] == "awaiting_approval"
    assert types(second) == [
        "run_started",
        "approval_decided",
        "query_executed",
        "chart_recommended",
        "summarized",
        "done",
    ]
    assert second[1]["decision"] == "approve" and second[-1]["status"] == "answered"
    actions = [(e.action, e.status, e.decision) for e in h.audit.entries]
    assert actions == [
        ("question", "awaiting_approval", None),
        ("approval", "answered", "approve"),
    ]
    assert h.audit.entries[1].approver_id == ANA.user_id


async def test_rejecting_a_paused_run_ends_it(h: Harness) -> None:
    await h.use_graph([understood(), draft(GOOD_SQL)], costs=[50_000.0])
    run_id = (await h.stream("/runs", {"question": "q"}))[0]["run_id"]

    events = await h.stream(f"/runs/{run_id}/approval", {"action": "reject"})

    assert types(events) == ["run_started", "approval_decided", "done"]
    assert events[-1]["status"] == "rejected"


async def test_only_the_owner_can_decide_and_only_while_paused(h: Harness) -> None:
    await h.use_graph([understood(), draft(GOOD_SQL), "42."], costs=[50_000.0])
    run_id = (await h.stream("/runs", {"question": "q"}))[0]["run_id"]

    h.principal = BOB
    other = await h.client.post(f"/runs/{run_id}/approval", json={"action": "approve"})
    missing = await h.client.post(f"/runs/{uuid.uuid4()}/approval", json={"action": "approve"})
    h.principal = ANA
    bad = await h.client.post(f"/runs/{run_id}/approval", json={"action": "edit"})  # no sql
    await h.stream(f"/runs/{run_id}/approval", {"action": "approve"})
    again = await h.client.post(f"/runs/{run_id}/approval", json={"action": "approve"})

    assert other.status_code == missing.status_code == 404
    assert again.status_code == 409
    assert bad.status_code == 422
    assert len(h.audit.entries) == 2  # refused requests never start a run


async def test_run_endpoints_require_credentials(settings: Settings) -> None:
    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ask = await client.post("/runs", json={"question": "q"})
        decide = await client.post(f"/runs/{uuid.uuid4()}/approval", json={"action": "approve"})

    assert ask.status_code == decide.status_code == 401


async def test_openapi_types_the_event_stream(h: Harness) -> None:
    schema = (await h.client.get("/openapi.json")).json()

    for path in ("/runs", "/runs/{run_id}/approval"):
        operation = schema["paths"][path]["post"]
        item = operation["responses"]["200"]["content"]["text/event-stream"]["itemSchema"]
        data = item["properties"]["data"]["contentSchema"]
        assert "security" in operation
        assert data["discriminator"]["propertyName"] == "type"
        assert {"done", "error", "approval_required", "sql_validated"} <= set(
            data["discriminator"]["mapping"]
        )
    assert "AgentStatus" in schema["components"]["schemas"]


@pytest.mark.integration
async def test_conversation_ownership_and_turns_are_kept(
    h: Harness, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    async def session() -> AsyncIterator[AsyncSession]:
        async with db_sessionmaker() as s:
            yield s

    h.app.dependency_overrides[get_session] = session
    async with db_sessionmaker() as s:
        store = AuthStore(s)
        ana = await store.create_user("ana@example.com", "correct horse battery staple")
        bob = await store.create_user("bob@example.com", "correct horse battery staple")
        conversation = await ConversationStore(s).create(ana.id)
        await s.commit()
    h.principal = Principal(bob.id, bob.email, "jwt")
    await h.use_graph([understood(), draft(GOOD_SQL), "42."], costs=[12.5])

    refused = await h.client.post(
        "/runs", json={"question": "q", "conversation_id": str(conversation)}
    )
    h.principal = Principal(ana.id, ana.email, "jwt")
    events = await h.stream("/runs", {"question": "q", "conversation_id": str(conversation)})

    assert refused.status_code == 404 and len(h.audit.entries) == 1  # only the second run
    assert events[0]["conversation_id"] == str(conversation)
    assert events[-1]["status"] == "answered"
    async with db_sessionmaker() as s:
        (turn,) = await ConversationStore(s).history(conversation, user_id=ana.id)
    assert turn.question == "q" and turn.columns == ("customers",)
