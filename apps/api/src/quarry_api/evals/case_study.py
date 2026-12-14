"""Case study data (T22): real-model eval reports + hand-labelled failures -> one JSON for the web.

Usage (from apps/api, after the runs documented in `docs/CASE_STUDY.md`):
``uv run python -m quarry_api.evals.case_study [--reports DIR] [--failures FILE] [--out FILE]``

Reads every `<reports>/<run>/execution_accuracy.json` (one model each) and
`<reports>/ablations/ablations.json`, joins each miss with its hand-assigned failure category from
`--failures`, and writes the compact JSON the `/case-study` page renders. It refuses incomplete
runs (pending items) and misses without a label, so the page can only show finished, reviewed
numbers. Nothing here calls a model.
"""

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from quarry_api.evals.harness import EVALS_DIR, REPORT_NAME

DEFAULT_REPORTS = EVALS_DIR / "reports" / "t22"
DEFAULT_FAILURES = EVALS_DIR / "case_study_failures.json"
DEFAULT_OUT = EVALS_DIR.parents[1] / "web" / "lib" / "caseStudyData.json"
CATEGORIES = {
    "schema_retrieval": "Schema retrieval missed a needed table",
    "wrong_join": "Wrong join, table or column",
    "ambiguous_question": "Ambiguous question (a defensible reading the gold did not take)",
    "date_logic": "Date logic (periods, buckets, relative dates)",
    "aggregation": "Aggregation error (wrong measure, grouping, rounding or ratio)",
    "business_rule": "Business rule missed (revenue excludes cancelled/refunded, ...)",
    "output_shape": "Right data, wrong shape (extra/missing columns, tie order)",
    "unrequested_order": "Right rows; the gold fixes an order the question does not ask for",
    "provider_error": "Provider or format failure (no SQL produced)",
}


def load_run(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if data["meta"].get("pending"):
        raise ValueError(f"{path} is incomplete ({data['meta']['pending']} pending): --resume it")
    return data


def label_misses(
    run: dict[str, Any], labels: dict[tuple[str, str], dict[str, str]]
) -> list[dict[str, Any]]:
    model = run["meta"]["model"]
    misses = []
    for item in run["items"]:
        if item["correct"]:
            continue
        label = labels.get((model, item["id"]))
        if label is None:
            raise ValueError(f"miss {item['id']} of {model} has no label in the failures file")
        if label["category"] not in CATEGORIES:
            raise ValueError(f"unknown category {label['category']!r} for {item['id']}")
        misses.append(
            {
                "id": item["id"],
                "difficulty": item["difficulty"],
                "category": label["category"],
                "note": label["note"],
                "status": item["status"],
            }
        )
    return misses


def summarize_run(run: dict[str, Any], misses: Sequence[dict[str, Any]]) -> dict[str, Any]:
    meta, overall = run["meta"], run["overall"]

    def pick(m: dict[str, Any]) -> dict[str, Any]:
        keys = ("items", "execution_accuracy", "valid_sql_rate", "repaired",
                "repair_success_rate", "blocked_rate", "latency_ms_p50", "latency_ms_p95",
                "tokens_per_item", "cost_usd")  # fmt: skip
        return {k: m[k] for k in keys}

    unrequested = sum(m["category"] == "unrequested_order" for m in misses)
    return {
        "provider": meta["provider"],
        "model": meta["model"],
        "generated_at": meta["generated_at"],
        "overall": pick(overall),
        # Dataset strictness, not a model error: counts right rows whose order was not asked for.
        "order_lenient_accuracy": overall["execution_accuracy"] + unrequested / overall["items"],
        "by_difficulty": {d: pick(m) for d, m in run["by_difficulty"].items()},
        "failures": dict(Counter(m["category"] for m in misses).most_common()),
        "misses": list(misses),
    }


def build(reports: Path, failures: Path) -> dict[str, Any]:
    labels = {
        (raw["model"], raw["id"]): raw for raw in json.loads(failures.read_text(encoding="utf-8"))
    }
    runs = []
    for path in sorted(reports.glob(f"*/{REPORT_NAME}.json")):
        if path.parent.name == "ablations":
            continue
        run = load_run(path)
        runs.append(summarize_run(run, label_misses(run, labels)))
    ablations_path = reports / "ablations" / "ablations.json"
    ablations = None
    if ablations_path.exists():
        data = json.loads(ablations_path.read_text(encoding="utf-8"))
        if data["meta"].get("pending"):
            raise ValueError(f"{ablations_path} is incomplete: --resume it")
        ablations = {
            "model": data["meta"]["model"],
            "items": data["meta"]["items"],
            "variants": [
                {
                    "variant": v["variant"],
                    "description": v["description"],
                    "execution_accuracy": v["metrics"]["execution_accuracy"],
                    "valid_sql_rate": v["metrics"]["valid_sql_rate"],
                    "schema_recall": v["schema_recall"],
                    "input_tokens_per_item": round(v["input_tokens_per_item"], 1),
                    "output_tokens_per_item": round(v["output_tokens_per_item"], 1),
                    "latency_ms_p50": v["metrics"]["latency_ms_p50"],
                }
                for v in data["variants"]
            ],
        }
    return {"categories": CATEGORIES, "runs": runs, "ablations": ablations}


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build the /case-study page data.")
    parser.add_argument("--reports", type=Path, default=DEFAULT_REPORTS)
    parser.add_argument("--failures", type=Path, default=DEFAULT_FAILURES)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    data = build(args.reports, args.failures)
    args.out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for run in data["runs"]:
        print(f"{run['model']}: {run['overall']['execution_accuracy']:.1%} {run['failures']}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
