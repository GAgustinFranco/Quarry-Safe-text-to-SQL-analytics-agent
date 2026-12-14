"""Audit rows from agent runs: unit tests on the row builder, integration tests on the app DB."""

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from test_agent_graph import GOOD_SQL, draft, run, understood

from quarry_api.agent import AgentState, AgentStatus, Attempt
from quarry_api.audit import AuditContext, AuditEntry, AuditLog, audited_run, entry_from_state
from quarry_api.auth import AuthStore, Principal
from quarry_api.logging_config import request_id_var
from quarry_api.providers import ProviderError

USER = Principal(uuid.UUID(int=1), "ana@example.com", "jwt")
QUESTION_CTX = AuditContext(USER, "question", run_id="run-1")


async def test_answered_run_records_sql_tokens_and_latency() -> None:
    state, _, _ = await run([understood(), draft(GOOD_SQL), "We have 42 customers."])

    entry = entry_from_state(QUESTION_CTX, state, 12.345)

    assert entry.status == "answered"
    assert entry.question == "How many customers do we have?"
    assert entry.sql == "SELECT COUNT(*) AS customers FROM customers LIMIT 101"
    assert entry.blocked_reason is None and entry.error is None
    assert entry.user_id == USER.user_id and entry.auth_method == "jwt" and entry.run_id == "run-1"
    assert entry.llm_calls == 3
    assert entry.input_tokens == sum(u.input_tokens for u in state["usages"]) > 0
    assert entry.output_tokens > 0 and entry.latency_ms == 12.35
    assert entry.approver_id is None and entry.decision is None


async def test_blocked_run_records_the_validator_reason() -> None:
    state, _, _ = await run([understood(), *map(draft, ["DELETE FROM customers"] * 4)])

    entry = entry_from_state(QUESTION_CTX, state, 1.0)

    assert entry.status == "blocked"
    assert entry.sql == "DELETE FROM customers"  # the rejected candidate, for review
    assert entry.blocked_reason is not None
    assert entry.blocked_reason.startswith("data_modifying: ")


def test_failed_run_records_the_error_and_cost() -> None:
    state: AgentState = {
        "question": "q",
        "status": AgentStatus.FAILED,
        "error": "query timed out",
        "cost": 12.5,
        "attempts": [Attempt("SELECT 1", "execution", "query timed out", "timeout")],
    }

    entry = entry_from_state(QUESTION_CTX, state, 1.0)

    assert (entry.status, entry.error, entry.cost_estimate) == ("failed", "query timed out", 12.5)
    assert entry.blocked_reason is None


def test_approval_records_the_approver_and_decision() -> None:
    state: AgentState = {"question": "q", "status": AgentStatus.REJECTED, "decision": "reject"}
    approver = Principal(uuid.UUID(int=2), "bob@example.com", "api_key")

    entry = entry_from_state(AuditContext(approver, "approval", run_id="run-1"), state, 1.0)

    assert entry.action == "approval" and entry.question == "q"
    assert (entry.approver_id, entry.decision, entry.status) == (
        approver.user_id,
        "reject",
        "rejected",
    )


def test_exception_records_only_its_type() -> None:
    exc = RuntimeError("connection to postgresql://quarry:hunter2@db failed")

    entry = entry_from_state(QUESTION_CTX, None, 1.0, exc=exc)

    assert (entry.status, entry.error) == ("error", "RuntimeError")


def test_request_id_comes_from_the_request_context() -> None:
    token = request_id_var.set("req-42")
    try:
        assert entry_from_state(QUESTION_CTX, {}, 1.0).request_id == "req-42"
    finally:
        request_id_var.reset(token)


def test_long_text_is_clipped() -> None:
    entry = entry_from_state(QUESTION_CTX, {"question": "x" * 10_000, "sql": "y" * 20_000}, 1.0)

    assert entry.question is not None and len(entry.question) == 4_000
    assert entry.sql is not None and len(entry.sql) == 10_000


# --- with the app DB -----------------------------------------------------------------------


@pytest.fixture
async def principal(db_session: AsyncSession) -> Principal:
    user = await AuthStore(db_session).create_user("ana@example.com", "correct horse battery")
    await db_session.commit()
    return Principal(user.id, user.email, "jwt")


async def audit_rows(session: AsyncSession, user_id: uuid.UUID) -> list[AuditEntry]:
    """This test's rows only: the app DB may already hold audit rows from earlier runs."""
    query = select(AuditEntry).where(AuditEntry.user_id == user_id).order_by(AuditEntry.id)
    return list((await session.scalars(query)).all())


@pytest.mark.integration
async def test_every_run_writes_one_row_including_blocked_and_crashed(
    principal: Principal,
    db_sessionmaker: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    log = AuditLog(db_sessionmaker)
    ctx = AuditContext(principal, "question", run_id="r")
    answered, _, _ = await run([understood(), draft(GOOD_SQL), "42."])
    blocked, _, _ = await run([understood(), *map(draft, ["DROP TABLE customers"] * 4)])

    async def crash() -> AgentState:
        raise ProviderError("boom")

    async def done(state: AgentState) -> AgentState:
        return state

    await audited_run(log, ctx, lambda: done(answered))
    await audited_run(log, ctx, lambda: done(blocked))
    with pytest.raises(ProviderError):
        await audited_run(log, ctx, crash)

    rows = await audit_rows(db_session, principal.user_id)
    assert [r.status for r in rows] == ["answered", "blocked", "error"]
    assert all(r.user_id == principal.user_id and r.latency_ms >= 0 for r in rows)
    assert rows[1].blocked_reason is not None and rows[2].error == "ProviderError"
    assert rows[0].input_tokens > 0 and rows[0].created_at is not None
