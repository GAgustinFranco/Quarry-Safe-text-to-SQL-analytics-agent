"""Approval runs survive a restart: Postgres checkpointer on the app DB (skipped if unreachable).

A "restart" here closes the checkpointer connection and builds a brand-new graph, deps, LLM and
executor; the only thing shared between the two halves is the thread id and the app DB.
"""

import uuid

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT
from test_agent_graph import GOOD_SQL, OK_RESULT, QUESTION, ScriptedExecutor, draft, understood

from quarry_api.agent import (
    AgentDeps,
    AgentStatus,
    ApprovalDecision,
    build_graph,
    resume_agent,
    run_agent,
)
from quarry_api.agent.checkpoint import postgres_checkpointer
from quarry_api.catalog.retrieval import SchemaRetriever, build_catalog
from quarry_api.config import Settings
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM

pytestmark = pytest.mark.integration

NORMALIZED = "SELECT COUNT(*) AS customers FROM customers LIMIT 101"


@pytest.fixture(scope="module")
def conninfo() -> str:
    conninfo = Settings().app_db_conninfo()
    try:
        psycopg.connect(conninfo).close()
    except psycopg.OperationalError:
        pytest.skip("app DB not reachable (docker compose up -d)")
    return conninfo


async def make_deps(script: list[str], executor: ScriptedExecutor) -> AgentDeps:
    embedder = FakeEmbedder()
    retriever = SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder)
    return AgentDeps(
        llm=FakeLLM(script), retriever=retriever, executor=executor, approval_threshold=1_000
    )


@pytest.mark.parametrize(
    ("decision", "status", "executed"),
    [
        (ApprovalDecision(action="approve"), AgentStatus.ANSWERED, [NORMALIZED]),
        (ApprovalDecision(action="reject"), AgentStatus.REJECTED, []),
        (
            ApprovalDecision(action="edit", sql="SELECT count(*) AS n FROM orders"),
            AgentStatus.ANSWERED,
            ["SELECT COUNT(*) AS n FROM orders LIMIT 101"],
        ),
    ],
)
async def test_paused_run_survives_restart_and_resumes(
    conninfo: str, decision: ApprovalDecision, status: AgentStatus, executed: list[str]
) -> None:
    thread = f"test-{uuid.uuid4()}"

    # Process 1: the run pauses on a costly plan and its state is checkpointed.
    first = ScriptedExecutor([], costs=[50_000.0])
    async with postgres_checkpointer(conninfo) as saver:
        graph = build_graph(await make_deps([understood(), draft(GOOD_SQL)], first), saver)
        state = await run_agent(graph, QUESTION, thread_id=thread)
    assert state["status"] is AgentStatus.AWAITING_APPROVAL
    assert first.executed == []

    # Process 2: fresh objects; only the summary is left in the new LLM's script.
    second = ScriptedExecutor([OK_RESULT])
    async with postgres_checkpointer(conninfo) as saver:
        graph = build_graph(await make_deps(["Summary."], second), saver)
        state = await resume_agent(graph, thread, decision)
        await saver.adelete_thread(thread)

    assert state["status"] is status
    assert second.executed == executed
    assert second.explained == []  # the gate decision came from the checkpoint
    assert state["question"] == QUESTION and state["approval"] is not None
    if status is AgentStatus.ANSWERED:
        assert state["summary"] == "Summary."
        assert state["result"] == OK_RESULT
