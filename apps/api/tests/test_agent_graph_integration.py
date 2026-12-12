"""The agent graph against the seeded analytics DB (read-only role), with the fake LLM.

Skipped when the DB is unreachable. Proves a DB error from Postgres is fed back and repaired.
"""

import json

import psycopg
import pytest
from catalog_fixtures import SNAPSHOT

from quarry_api.agent import AgentDeps, AgentStatus, build_graph, run_agent
from quarry_api.catalog.retrieval import SchemaRetriever, build_catalog
from quarry_api.config import Settings
from quarry_api.providers.embeddings import FakeEmbedder
from quarry_api.providers.fake import FakeLLM
from quarry_api.sql.executor import SafeExecutor

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    settings = Settings()
    try:
        psycopg.connect(settings.analytics_conninfo()).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    return settings


async def test_real_db_error_is_repaired_end_to_end(settings: Settings) -> None:
    llm = FakeLLM(
        [
            json.dumps({"answerable": True, "question": "How many customers are there?"}),
            json.dumps({"sql": "SELECT count(no_such_column) AS n FROM customers"}),
            json.dumps({"sql": "SELECT count(*) AS n FROM customers"}),
            "There are many customers.",
        ]
    )
    embedder = FakeEmbedder()
    retriever = SchemaRetriever(await build_catalog(SNAPSHOT, embedder), embedder)
    deps = AgentDeps(llm=llm, retriever=retriever, executor=SafeExecutor.from_settings(settings))

    state = await run_agent(build_graph(deps), "how many customers?")

    assert state["status"] is AgentStatus.ANSWERED
    assert state["repairs"] == 1
    assert state["attempts"][0].code == "undefined_column"
    assert "no_such_column" in llm.calls[2][-1].content
    assert state["result"].columns == ("n",)
    assert state["result"].rows[0][0] > 0
