"""Export the text-to-SQL eval sets and the agent's eval results in formats Assay understands.

Usage (from apps/api):
``uv run python -m quarry_api.evals.assay dataset [--dataset PATH]... [--out DIR]``
``uv run python -m quarry_api.evals.assay results REPORT.json... [--label NAME] [--out DIR]``

`dataset` writes `assay_dataset.csv`, which Assay's CSV import accepts as is (columns `key`,
`question`, `expected_answer`, `category`): key = item id, question = the agent's prompt (BIRD
evidence included), expected answer = gold SQL, category = `difficulty/category`.

`results` turns one or more `execution_accuracy.json` reports of the same model (T18) into
`assay_results_<label>.json`: one Assay `RunResult`-shaped record per item and report (each
report is one repetition). Assay has no SQL execution check and can only score outputs it
generates itself, so the execution match Quarry computed travels as a precomputed check named
`execution_match`; Assay's `checks_pass_rate` then equals Quarry's execution accuracy.
`evals/assay_compare.py` compares two such files with Assay's own statistics engine.
"""

import argparse
import csv
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from quarry_api.evals.harness import DEFAULT_DATASETS, DEFAULT_OUT, EvalItem, load_items

FORMAT = "quarry-assay-results/v1"
CHECK = "execution_match"
CSV_COLUMNS = ("key", "question", "expected_answer", "category")
DATASET_NAME = "assay_dataset.csv"
_SHORT = 100  # Assay's limit for keys and categories
_LABEL = re.compile(r"[^A-Za-z0-9._-]+")


def dataset_rows(items: Sequence[EvalItem]) -> list[dict[str, str]]:
    """One Assay case per item; raises on what Assay's import rejects (duplicate or long keys)."""
    rows = []
    for item in items:
        row = {
            "key": item.id,
            "question": item.prompt,
            "expected_answer": item.sql,
            "category": f"{item.difficulty}/{item.category}",
        }
        if len(row["key"]) > _SHORT or len(row["category"]) > _SHORT:
            raise ValueError(f"{item.id}: key or category longer than {_SHORT} characters")
        rows.append(row)
    if len({row["key"] for row in rows}) != len(rows):
        raise ValueError("duplicate item ids: Assay case keys must be unique")
    return rows


def write_dataset(items: Sequence[EvalItem], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / DATASET_NAME
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(dataset_rows(items))
    return path


def result_record(item: dict[str, Any], repetition: int, meta: dict[str, Any]) -> dict[str, Any]:
    """A T18 report item as an Assay `RunResult` (completed; the verdict is the only check).

    Agent errors, clarifications and blocked runs stay `completed` with a failed check, so they
    count as misses like in Quarry's execution accuracy instead of vanishing from the metric.
    """
    passed = bool(item["correct"])
    details = "result matches the gold result" if passed else item.get("reason") or "no result"
    return {
        "key": item["id"],
        "repetition": repetition,
        "status": "completed",
        "output": item.get("sql") or "",
        "provider": meta["provider"],
        "model": meta["model"],
        "input_tokens": item["input_tokens"],
        "output_tokens": item["output_tokens"],
        "latency_ms": item["latency_ms"],
        "cost_usd": item["cost_usd"],
        "checks": [
            {
                "name": CHECK,
                "type": CHECK,
                "passed": passed,
                "details": f"{item['status']}: {details}",
            }
        ],
        "checks_passed": passed,
    }


def export_results(reports: Sequence[dict[str, Any]], label: str) -> dict[str, Any]:
    """Several reports of one model become repetitions of one Assay run."""
    if not reports:
        raise ValueError("at least one report is needed")
    first = reports[0]["meta"]
    model = (first["provider"], first["model"])
    keys = {item["id"] for item in reports[0]["items"]}
    for report in reports[1:]:
        if (report["meta"]["provider"], report["meta"]["model"]) != model:
            raise ValueError("repetitions must come from the same provider and model")
        if {item["id"] for item in report["items"]} != keys:
            raise ValueError("repetitions must cover the same items")
    results = [
        result_record(item, repetition, report["meta"])
        for repetition, report in enumerate(reports)
        for item in report["items"]
    ]
    return {
        "format": FORMAT,
        "run": {
            "label": label,
            "provider": model[0],
            "model": model[1],
            "datasets": first["datasets"],
            "cases": len(keys),
            "repetitions": len(reports),
            "checks": [{"name": CHECK, "type": CHECK}],
            "source_generated_at": [report["meta"]["generated_at"] for report in reports],
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        "results": results,
    }


def default_label(meta: dict[str, Any]) -> str:
    return _LABEL.sub("-", f"{meta['provider']}-{meta['model']}").strip("-")


def write_results(export: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"assay_results_{_LABEL.sub('-', export['run']['label'])}.json"
    path.write_text(json.dumps(export, indent=2) + "\n", encoding="utf-8")
    return path


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export eval data in Assay's formats.")
    sub = parser.add_subparsers(dest="command", required=True)
    dataset = sub.add_parser("dataset", help="gold sets -> Assay dataset CSV")
    dataset.add_argument("--dataset", type=Path, action="append", help="dataset JSON (repeatable)")
    dataset.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    results = sub.add_parser("results", help="execution_accuracy.json reports -> Assay results")
    results.add_argument("reports", type=Path, nargs="+", help="reports of one model (repetitions)")
    results.add_argument("--label", help="run label (default: provider-model)")
    results.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    if args.command == "dataset":
        items = load_items(args.dataset or list(DEFAULT_DATASETS))
        print(f"wrote {write_dataset(items, args.out)} ({len(items)} cases)")
        return
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in args.reports]
    export = export_results(reports, args.label or default_label(reports[0]["meta"]))
    run = export["run"]
    print(
        f"wrote {write_results(export, args.out)} "
        f"({run['cases']} cases x {run['repetitions']} repetitions)"
    )


if __name__ == "__main__":
    main()
