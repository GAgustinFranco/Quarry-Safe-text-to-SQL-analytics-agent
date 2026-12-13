"""Compare two exported Quarry runs with Assay's statistics engine (paired bootstrap per case).

Runs in Assay's environment, not Quarry's: it imports `app.services.stats` from Assay's API.

    uv run --directory <assay>/apps/api python <quarry>/apps/api/evals/assay_compare.py \
        BASELINE.json CANDIDATE.json [--out report.md]

The inputs are `assay_results_<label>.json` files from `python -m quarry_api.evals.assay results`.
Per-case values are built the way Assay's `run_metric_values` builds them from stored results
(completed results only; `checks_pass_rate` = 1.0/0.0 per result), then `summarize` and `compare`
are Assay's own functions, so the numbers match what Assay's `/compare` endpoint would report.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path.cwd()))  # Assay's API is not an installed package (uv package=false)
from app.services.stats import compare, summarize  # noqa: E402

METRICS = ("checks_pass_rate", "latency_ms", "cost_usd")


def metric_values(export: dict[str, Any]) -> dict[str, dict[str, list[float]]]:
    values: dict[str, dict[str, list[float]]] = {name: defaultdict(list) for name in METRICS}
    for result in export["results"]:
        if result["status"] != "completed":
            continue
        key = result["key"]
        if result["checks_passed"] is not None:
            values["checks_pass_rate"][key].append(1.0 if result["checks_passed"] else 0.0)
        values["latency_ms"][key].append(float(result["latency_ms"]))
        values["cost_usd"][key].append(float(result["cost_usd"]))
    return values


def report(baseline: dict[str, Any], candidate: dict[str, Any]) -> str:
    base, cand = metric_values(baseline), metric_values(candidate)
    b, c = baseline["run"], candidate["run"]
    lines = [
        "# Assay comparison of Quarry runs",
        "",
        f"- Baseline: `{b['label']}` ({b['provider']} / {b['model']}, "
        f"{b['cases']} cases x {b['repetitions']} reps)",
        f"- Candidate: `{c['label']}` ({c['provider']} / {c['model']}, "
        f"{c['cases']} cases x {c['repetitions']} reps)",
        "- `checks_pass_rate` = execution accuracy (check `execution_match`); 95% bootstrap CIs.",
        "",
        "| Metric | Baseline (CI) | Candidate (CI) | Diff (CI), paired | Significant |",
        "|---|---|---|---|---|",
    ]
    for name in METRICS:
        sb, sc, diff = summarize(base[name]), summarize(cand[name]), compare(base[name], cand[name])
        if sb is None or sc is None or diff is None:
            lines.append(f"| {name} | — | — | — | — |")
            continue
        lines.append(
            f"| {name} | {sb.mean:.3f} [{sb.ci_low:.3f}, {sb.ci_high:.3f}] "
            f"| {sc.mean:.3f} [{sc.ci_low:.3f}, {sc.ci_high:.3f}] "
            f"| {diff.difference:+.3f} [{diff.ci_low:+.3f}, {diff.ci_high:+.3f}] "
            f"(n={diff.n_cases}) "
            f"| {'yes' if diff.significant else 'no'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path, help="also write the Markdown report here")
    args = parser.parse_args()
    exports = [json.loads(p.read_text(encoding="utf-8")) for p in (args.baseline, args.candidate)]
    text = report(*exports)
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
