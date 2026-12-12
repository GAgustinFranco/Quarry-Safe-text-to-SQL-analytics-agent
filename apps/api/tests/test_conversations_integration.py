"""ConversationStore on the real app DB, inside a transaction that is rolled back."""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import quarry_api.conversations  # noqa: F401  (registers its tables on Base.metadata)
from quarry_api.agent import Turn
from quarry_api.agent.conversation import MAX_CONTEXT_TURNS
from quarry_api.catalog.models import Base
from quarry_api.config import Settings
from quarry_api.conversations import ConversationNotFound, ConversationStore
from quarry_api.db import create_engine, ping

pytestmark = pytest.mark.integration


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_engine(Settings(environment="test", app_db_connect_timeout_s=2))
    if not await ping(engine):
        await engine.dispose()
        pytest.skip("app DB not reachable (run `docker compose up -d app-db`)")
    async with engine.connect() as conn:
        transaction = await conn.begin()
        tables = [Base.metadata.tables[n] for n in ("conversations", "conversation_turns")]
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        async with AsyncSession(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        await transaction.rollback()
    await engine.dispose()


async def test_store_returns_the_latest_turns_oldest_first(session: AsyncSession) -> None:
    store = ConversationStore(session)
    conversation_id = await store.create()
    assert await store.history(conversation_id) == []

    turns = [
        Turn(question=f"q{i}", task=f"t{i}", sql=f"SELECT {i}", columns=("a", "b"), row_count=i)
        for i in range(5)
    ]
    for turn in turns:
        await store.append(conversation_id, turn)
    await store.append(conversation_id, Turn(question="vague", clarification="Which period?"))

    history = await store.history(conversation_id)

    assert len(history) == MAX_CONTEXT_TURNS
    assert history == [turns[3], turns[4], Turn(question="vague", clarification="Which period?")]
    assert await store.history(conversation_id, limit=10) == [*turns, history[-1]]


async def test_conversations_are_isolated(session: AsyncSession) -> None:
    store = ConversationStore(session)
    first, second = await store.create(), await store.create()
    await store.append(first, Turn(question="only in first"))

    assert await store.history(second) == []


async def test_unknown_conversation_is_rejected(session: AsyncSession) -> None:
    store = ConversationStore(session)
    with pytest.raises(ConversationNotFound):
        await store.history(uuid.uuid4())
    with pytest.raises(ConversationNotFound):
        await store.append(uuid.uuid4(), Turn(question="q"))
