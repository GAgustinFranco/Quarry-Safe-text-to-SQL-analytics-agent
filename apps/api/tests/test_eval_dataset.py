"""The text-to-SQL evaluation dataset (evals/, T17): shape, validator and real execution.

Every gold query must pass the same validator the agent uses and run through the read-only
executor on the seeded demo DB, so the T18 harness compares against answers that really exist.
The execution test is skipped when the analytics DB is unreachable.
"""

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import psycopg
import pytest

from quarry_api.config import Settings
from quarry_api.sql.executor import SafeExecutor
from quarry_api.sql.validator import validate_sql

EVALS = Path(__file__).resolve().parents[1] / "evals"
GOLD = EVALS / "text_to_sql_gold.json"
ADAPTED = EVALS / "text_to_sql_adapted.json"

DIFFICULTIES = {"easy", "medium", "hard"}
CATEGORIES = {
    "aggregation", "filtering", "grouping", "time_series", "join", "ranking", "subquery",
    "set_operation", "window", "ratio", "null_handling", "business_metric",
}  # fmt: skip
# Results must not depend on when the eval runs (the demo data has a fixed "today").
NON_DETERMINISTIC = re.compile(
    r"\b(now|current_date|current_timestamp|localtimestamp|random)\b", re.IGNORECASE
)


def load(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return items


ALL_ITEMS = load(GOLD) + load(ADAPTED)


def test_gold_set_has_about_100_items_across_difficulties() -> None:
    gold = load(GOLD)
    assert len(gold) == 100
    counts = Counter(item["difficulty"] for item in gold)
    assert set(counts) == DIFFICULTIES
    assert min(counts.values()) >= 20


def test_items_are_well_formed() -> None:
    ids = [item["id"] for item in ALL_ITEMS]
    assert len(ids) == len(set(ids))
    for item in ALL_ITEMS:
        assert item["difficulty"] in DIFFICULTIES, item["id"]
        assert item["category"] in CATEGORIES, item["id"]
        assert isinstance(item["order_matters"], bool), item["id"]
        assert item["question"].strip() and item["sql"].strip(), item["id"]
        assert not NON_DETERMINISTIC.search(item["sql"]), item["id"]
        if item["order_matters"]:
            assert "ORDER BY" in item["sql"], item["id"]


def test_adapted_subset_documents_its_source() -> None:
    adapted = load(ADAPTED)
    assert {item["source"] for item in adapted} == {"spider", "bird"}
    for item in adapted:
        assert item["adapted_from"].strip(), item["id"]
        if item["source"] == "bird":
            assert item["evidence"].strip(), item["id"]


@pytest.mark.parametrize("item", ALL_ITEMS, ids=lambda item: str(item["id"]))
def test_gold_sql_passes_the_validator(item: dict[str, Any]) -> None:
    verdict = validate_sql(item["sql"])
    assert verdict.ok, verdict.reason


@pytest.fixture(scope="module")
def executor() -> SafeExecutor:
    settings = Settings()
    try:
        psycopg.connect(settings.analytics_conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError:
        pytest.skip("analytics DB not reachable or not seeded (run the seed, see docs)")
    return SafeExecutor.from_settings(settings)


@pytest.mark.integration
def test_every_gold_sql_executes_read_only_with_a_complete_result(executor: SafeExecutor) -> None:
    for item in ALL_ITEMS:
        result = executor.execute(validate_sql(item["sql"]))
        assert result.truncated is None, item["id"]
        assert result.row_count > 0, item["id"]
