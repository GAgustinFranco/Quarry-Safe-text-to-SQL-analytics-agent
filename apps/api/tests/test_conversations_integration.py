"""ConversationStore on the real app DB, inside a transaction that is rolled back."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from quarry_api.agent import Turn
from quarry_api.agent.conversation import MAX_CONTEXT_TURNS
from quarry_api.auth import AuthStore
from quarry_api.conversations import ConversationNotFound, ConversationStore

pytestmark = pytest.mark.integration


@pytest.fixture
async def user_id(db_session: AsyncSession) -> uuid.UUID:
    return (
        await AuthStore(db_session).create_user("owner@example.com", "correct horse battery")
    ).id


@pytest.fixture
def session(db_session: AsyncSession) -> AsyncSession:
    return db_session


async def test_store_returns_the_latest_turns_oldest_first(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    store = ConversationStore(session)
    conversation_id = await store.create(user_id)
    assert await store.history(conversation_id, user_id=user_id) == []

    turns = [
        Turn(question=f"q{i}", task=f"t{i}", sql=f"SELECT {i}", columns=("a", "b"), row_count=i)
        for i in range(5)
    ]
    for turn in turns:
        await store.append(conversation_id, turn, user_id=user_id)
    await store.append(
        conversation_id, Turn(question="vague", clarification="Which period?"), user_id=user_id
    )

    history = await store.history(conversation_id, user_id=user_id)

    assert len(history) == MAX_CONTEXT_TURNS
    assert history == [turns[3], turns[4], Turn(question="vague", clarification="Which period?")]
    assert await store.history(conversation_id, user_id=user_id, limit=10) == [*turns, history[-1]]


async def test_conversations_are_isolated(session: AsyncSession, user_id: uuid.UUID) -> None:
    store = ConversationStore(session)
    first, second = await store.create(user_id), await store.create(user_id)
    await store.append(first, Turn(question="only in first"), user_id=user_id)

    assert await store.history(second, user_id=user_id) == []


async def test_unknown_conversation_is_rejected(session: AsyncSession, user_id: uuid.UUID) -> None:
    store = ConversationStore(session)
    with pytest.raises(ConversationNotFound):
        await store.history(uuid.uuid4(), user_id=user_id)
    with pytest.raises(ConversationNotFound):
        await store.append(uuid.uuid4(), Turn(question="q"), user_id=user_id)


async def test_another_users_conversation_looks_missing(
    session: AsyncSession, user_id: uuid.UUID
) -> None:
    store = ConversationStore(session)
    conversation_id = await store.create(user_id)
    intruder = await AuthStore(session).create_user("intruder@example.com", "another long secret")

    with pytest.raises(ConversationNotFound):
        await store.history(conversation_id, user_id=intruder.id)
    with pytest.raises(ConversationNotFound):
        await store.append(conversation_id, Turn(question="q"), user_id=intruder.id)
