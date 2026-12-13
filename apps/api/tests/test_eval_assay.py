"""Assay export (T20): the dataset CSV follows Assay's import rules and the results carry the
execution verdict so that Assay's checks_pass_rate equals Quarry's execution accuracy."""

import csv
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from quarry_api.evals.assay import CHECK, CSV_COLUMNS, FORMAT, export_results, main
from quarry_api.evals.harness import DEFAULT_DATASETS, ItemResult, build_report, load_items

ITEMS = load_items(DEFAULT_DATASETS)


def test_dataset_csv_follows_assay_import_rules(tmp_path: Path) -> None:
    main(["dataset", "--out", str(tmp_path)])
    with (tmp_path / "assay_dataset.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.reader(file))
    header, records = rows[0], [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]
    assert tuple(header) == CSV_COLUMNS  # Assay: required + optional columns only
    assert len(records) == len(ITEMS) == 113
    assert len({r["key"] for r in records}) == len(records)
    for record in records:
        assert all(value.strip() for value in record.values())
        assert len(record["key"]) <= 100 and len(record["category"]) <= 100
    by_key = {r["key"]: r for r in records}
    bird = next(item for item in ITEMS if item.evidence)
    assert by_key[bird.id]["question"] == bird.prompt  # evidence included, newline round-trips
    assert by_key[bird.id]["expected_answer"] == bird.sql
    assert by_key[bird.id]["category"] == f"{bird.difficulty}/{bird.category}"


def item(id: str, *, correct: bool, status: str = "answered") -> ItemResult:
    return ItemResult(
        id=id,
        dataset="gold.json",
        difficulty="easy",
        category="aggregation",
        status=status,
        correct=correct,
        valid_sql=status == "answered",
        repairs=0,
        latency_ms=10.0,
        input_tokens=5,
        output_tokens=2,
        cost_usd=0.0,
        sql="SELECT 1" if status == "answered" else None,
        reason=None if correct else "values differ",
    )


def report(items: list[ItemResult], model: str = "m1") -> dict[str, Any]:
    meta = {"provider": "fake", "model": model, "datasets": ["gold.json"], "generated_at": "t"}
    return build_report(items, meta).to_json()


def test_results_keep_misses_as_failed_checks_so_pass_rate_equals_accuracy() -> None:
    items = [
        item("q1", correct=True),
        item("q2", correct=False),
        item("q3", correct=False, status="error"),
    ]
    export = export_results([report(items)], "base")
    assert export["format"] == FORMAT
    results = {r["key"]: r for r in export["results"]}
    assert all(r["status"] == "completed" and r["repetition"] == 0 for r in results.values())
    assert [r["checks_passed"] for r in results.values()] == [True, False, False]
    check = results["q3"]["checks"][0]
    assert check["type"] == CHECK and not check["passed"] and check["details"].startswith("error:")
    assert results["q3"]["output"] == ""
    pass_rate = sum(r["checks_passed"] for r in results.values()) / len(results)
    assert pass_rate == report(items)["overall"]["execution_accuracy"]


def test_several_reports_become_repetitions_of_one_model() -> None:
    first = [item("q1", correct=True), item("q2", correct=False)]
    second = [replace(first[0], correct=False), first[1]]
    export = export_results([report(first), report(second)], "base")
    assert export["run"]["repetitions"] == 2 and export["run"]["cases"] == 2
    assert [(r["key"], r["repetition"]) for r in export["results"]] == [
        ("q1", 0),
        ("q2", 0),
        ("q1", 1),
        ("q2", 1),
    ]
    with pytest.raises(ValueError, match="same provider and model"):
        export_results([report(first), report(first, model="m2")], "x")
    with pytest.raises(ValueError, match="same items"):
        export_results([report(first), report(first[:1])], "x")


def test_results_cli_writes_a_labelled_file(tmp_path: Path) -> None:
    source = tmp_path / "execution_accuracy.json"
    source.write_text(json.dumps(report([item("q1", correct=True)])), encoding="utf-8")
    main(["results", str(source), "--out", str(tmp_path)])
    export = json.loads((tmp_path / "assay_results_fake-m1.json").read_text(encoding="utf-8"))
    assert export["run"]["label"] == "fake-m1" and len(export["results"]) == 1
