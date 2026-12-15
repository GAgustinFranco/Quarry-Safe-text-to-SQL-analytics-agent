"""Postgres checkpointer for the agent graph: paused runs survive a process restart.

Checkpoints live in the app DB (read-write), never in the analytics DB. The serializer only
deserializes the state types listed here (LangGraph's strict msgpack allow-list), so a tampered
checkpoint row cannot instantiate arbitrary classes.

Run `python -m quarry_api.agent.checkpoint` before serving (the Docker CMD does): LangGraph's
migrations use `CREATE INDEX CONCURRENTLY`, which waits for every open transaction in the
database. Run lazily inside a request, it waits on that request's own idle auth transaction and
hangs forever on a fresh database. Once the migrations are recorded, `setup()` is a no-op.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from quarry_api.agent.chart import ChartSpec
from quarry_api.agent.graph import AgentStatus, ApprovalRequest, Attempt
from quarry_api.providers.base import Usage
from quarry_api.sql.executor import QueryResult, Truncation
from quarry_api.sql.validator import Verdict, Violation

STATE_TYPES: tuple[type, ...] = (
    AgentStatus,
    ApprovalRequest,
    Attempt,
    ChartSpec,
    QueryResult,
    Truncation,
    Usage,
    Verdict,
    Violation,
)


def make_serializer() -> JsonPlusSerializer:
    """Msgpack serializer that only revives our own state types (plus LangGraph's safe ones)."""
    return JsonPlusSerializer(
        allowed_msgpack_modules=[(t.__module__, t.__name__) for t in STATE_TYPES]
    )


@asynccontextmanager
async def postgres_checkpointer(conninfo: str) -> AsyncIterator[AsyncPostgresSaver]:
    """Open a checkpointer on the app DB and create/migrate its tables (idempotent)."""
    async with AsyncPostgresSaver.from_conn_string(conninfo, serde=make_serializer()) as saver:
        await saver.setup()
        yield saver


async def _setup(conninfo: str) -> None:
    async with postgres_checkpointer(conninfo):
        pass


def main() -> None:
    from quarry_api.config import get_settings

    # Selector loop: psycopg async does not run on Windows' default Proactor loop.
    asyncio.run(_setup(get_settings().app_db_conninfo()), loop_factory=asyncio.SelectorEventLoop)
    print("checkpointer tables ready")


if __name__ == "__main__":
    main()
