"""Conversations in the app DB: a session id plus its compact turns (see agent.conversation).

Each conversation belongs to one user: every store call takes the caller's id, and another user's
conversation behaves exactly like a missing one (404, no existence leak).

Only `Turn` fields are stored (question, understanding, validated SQL, column names, row count or
the clarification asked); never result rows. Reading back fetches just the latest turns the prompt
context can use, so history cost stays flat however long a conversation gets.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import ARRAY, DateTime, ForeignKey, Integer, Text, UniqueConstraint, func, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from quarry_api.agent.conversation import MAX_CONTEXT_TURNS, Turn
from quarry_api.auth.routes import CurrentPrincipal
from quarry_api.auth.store import User  # noqa: F401  (conversations.user_id references users)
from quarry_api.catalog.models import Base
from quarry_api.db import get_session


class ConversationNotFound(LookupError):
    pass


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationTurn(Base):
    __tablename__ = "conversation_turns"
    __table_args__ = (UniqueConstraint("conversation_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)  # 1-based order within the conversation
    question: Mapped[str] = mapped_column(Text)
    task: Mapped[str | None] = mapped_column(Text)
    sql: Mapped[str | None] = mapped_column(Text)
    columns: Mapped[list[str]] = mapped_column(ARRAY(Text))
    row_count: Mapped[int | None] = mapped_column(Integer)
    clarification: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationStore:
    """Create conversations, append turns and read the latest ones; the caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, user_id: uuid.UUID) -> uuid.UUID:
        conversation = Conversation(id=uuid.uuid4(), user_id=user_id)
        self._session.add(conversation)
        await self._session.flush()
        return conversation.id

    async def append(self, conversation_id: uuid.UUID, turn: Turn, *, user_id: uuid.UUID) -> None:
        await self._require(conversation_id, user_id)
        last = await self._session.scalar(
            select(func.max(ConversationTurn.position)).where(
                ConversationTurn.conversation_id == conversation_id
            )
        )
        self._session.add(
            ConversationTurn(
                conversation_id=conversation_id,
                position=(last or 0) + 1,
                question=turn.question,
                task=turn.task,
                sql=turn.sql,
                columns=list(turn.columns),
                row_count=turn.row_count,
                clarification=turn.clarification,
            )
        )
        await self._session.flush()  # the unique (conversation_id, position) catches a race

    async def history(
        self, conversation_id: uuid.UUID, *, user_id: uuid.UUID, limit: int = MAX_CONTEXT_TURNS
    ) -> list[Turn]:
        """The latest `limit` turns, oldest first."""
        await self._require(conversation_id, user_id)
        rows = await self._session.scalars(
            select(ConversationTurn)
            .where(ConversationTurn.conversation_id == conversation_id)
            .order_by(ConversationTurn.position.desc())
            .limit(limit)
        )
        return [
            Turn(
                question=row.question,
                task=row.task,
                sql=row.sql,
                columns=tuple(row.columns),
                row_count=row.row_count,
                clarification=row.clarification,
            )
            for row in reversed(rows.all())
        ]

    async def _require(self, conversation_id: uuid.UUID, user_id: uuid.UUID) -> None:
        conversation = await self._session.get(Conversation, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise ConversationNotFound(str(conversation_id))


class ConversationCreated(BaseModel):
    id: uuid.UUID


class TurnOut(BaseModel):
    question: str
    task: str | None
    sql: str | None
    columns: list[str]
    row_count: int | None
    clarification: str | None


router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.post("", response_model=ConversationCreated, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    principal: CurrentPrincipal, session: Annotated[AsyncSession, Depends(get_session)]
) -> ConversationCreated:
    conversation_id = await ConversationStore(session).create(principal.user_id)
    await session.commit()
    return ConversationCreated(id=conversation_id)


@router.get("/{conversation_id}/turns", response_model=list[TurnOut])
async def list_turns(
    conversation_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[TurnOut]:
    """The latest turns of one of the caller's conversations, oldest first."""
    try:
        turns = await ConversationStore(session).history(
            conversation_id, user_id=principal.user_id, limit=limit
        )
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Conversation not found") from None
    return [
        TurnOut(
            question=t.question,
            task=t.task,
            sql=t.sql,
            columns=list(t.columns),
            row_count=t.row_count,
            clarification=t.clarification,
        )
        for t in turns
    ]
