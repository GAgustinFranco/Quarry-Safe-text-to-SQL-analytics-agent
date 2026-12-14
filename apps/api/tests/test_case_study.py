"""Case-study data builder (T22): only finished runs with every miss labelled reach the page."""

import json
from pathlib import Path
from typing import Any

import pytest

from quarry_api.evals.case_study import build


def write_run(root: Path, name: str, items: list[dict[str, Any]], pending: int = 0) -> None:
    metrics = {
        "items": len(items), "execution_accuracy": 0.5, "valid_sql_rate": 1.0, "repaired": 0,
        "repair_success_rate": None, "blocked_rate": 0.0, "latency_ms_p50": 1.0,
        "latency_ms_p95": 2.0, "tokens_per_item": 10.0, "cost_usd": 0,
    }  # fmt: skip
    report = {
        "meta": {"provider": "p", "model": name, "generated_at": "t", "pending": pending},
        "overall": metrics,
        "by_difficulty": {"easy": metrics},
        "items": items,
    }
    (root / name).mkdir()
    (root / name / "execution_accuracy.json").write_text(json.dumps(report), encoding="utf-8")


ITEMS = [
    {"id": "q1", "difficulty": "easy", "correct": True, "status": "answered"},
    {"id": "q2", "difficulty": "easy", "correct": False, "status": "answered"},
]


def test_misses_get_their_labels_and_categories_are_counted(tmp_path: Path) -> None:
    write_run(tmp_path, "m1", ITEMS)
    failures = tmp_path / "failures.json"
    label = {"model": "m1", "id": "q2", "category": "date_logic", "note": "used now()"}
    failures.write_text(json.dumps([label]), encoding="utf-8")
    data = build(tmp_path, failures)
    (run,) = data["runs"]
    assert run["failures"] == {"date_logic": 1}
    assert run["misses"][0]["note"] == "used now()" and data["ablations"] is None


def test_unlabelled_misses_and_incomplete_runs_are_refused(tmp_path: Path) -> None:
    failures = tmp_path / "failures.json"
    failures.write_text("[]", encoding="utf-8")
    write_run(tmp_path, "m1", ITEMS)
    with pytest.raises(ValueError, match="no label"):
        build(tmp_path, failures)
    (tmp_path / "m1" / "execution_accuracy.json").unlink()
    write_run(tmp_path, "m2", ITEMS[:1], pending=3)
    with pytest.raises(ValueError, match="incomplete"):
        build(tmp_path, failures)
