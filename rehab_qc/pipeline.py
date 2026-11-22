"""把各模块串成一次可复跑的例会运行，并写出全部站点复查产物。"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import RULE_VERSION
from .calibration import CalibrationBook
from .cohort import build_cohort
from .comparison import compare_sites
from .io_utils import file_fingerprint, read_tables
from .reviews import (
    build_review_queue,
    guard_scope_change,
    reconcile_prior_actions,
)


def write_jsonl(path: Path, rows):
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            stream.write("\n")


def write_json(path: Path, payload):
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def run_pipeline(
    data_dir: Path,
    out_dir: Path,
    as_of: date,
    prior_snapshot: Path | None = None,
    requests_path: Path | None = None,
):
    tables, manifest = read_tables(data_dir)
    book = CalibrationBook(tables["calibration"])
    cohort_rows = build_cohort(tables, book, as_of)
    comparisons, stratum_evidence = compare_sites(
        cohort_rows, tables["review_policy"]
    )

    reconciled = []
    if prior_snapshot is not None:
        current_run_stub = {"case_results": cohort_rows}
        reconciled = reconcile_prior_actions(
            prior_snapshot, current_run_stub, book, as_of
        )

    requests = None
    if requests_path is not None:
        requests = [
            json.loads(line)
            for line in requests_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    current_run = {
        "case_results": cohort_rows,
        "comparisons": comparisons,
    }
    queue = build_review_queue(current_run, reconciled, requests)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # 保留本轮例会使用的原始输入，使冻结快照自包含、可复算
    import shutil

    preserved_inputs = ["case_actions.jsonl", "review_policy.jsonl"]
    for name in preserved_inputs:
        source = Path(data_dir) / name
        if source.exists():
            shutil.copyfile(source, out_dir / name)
    write_jsonl(out_dir / "case_results.jsonl", cohort_rows)
    write_jsonl(out_dir / "site_comparison.jsonl", comparisons)
    write_jsonl(out_dir / "stratum_evidence.jsonl", list(stratum_evidence.values()))
    write_jsonl(out_dir / "action_reconciliation.jsonl", reconciled)
    write_jsonl(out_dir / "review_queue.jsonl", queue)
    _write_station_sheets(out_dir, cohort_rows, comparisons, queue, reconciled)

    run_manifest = {
        "rule_version": RULE_VERSION,
        "as_of": as_of.isoformat(),
        "data_dir": str(data_dir),
        "prior_snapshot": str(prior_snapshot) if prior_snapshot else None,
        "input_fingerprints": file_fingerprint(data_dir, manifest),
        "counts": {
            "episodes": len(cohort_rows),
            "review_queue": len(queue),
            "reconciled_actions": len(reconciled),
        },
        "outputs": [
            "case_results.jsonl",
            "site_comparison.jsonl",
            "stratum_evidence.jsonl",
            "action_reconciliation.jsonl",
            "review_queue.jsonl",
            "station_sheets/",
            "case_actions.jsonl",
            "review_policy.jsonl",
        ],
    }
    write_json(out_dir / "run_manifest.json", run_manifest)
    return run_manifest, cohort_rows, comparisons, queue, reconciled


def _write_station_sheets(out_dir, cohort_rows, comparisons, queue, reconciled):
    stations = sorted({r["site"] for r in cohort_rows})
    sheets_dir = out_dir / "station_sheets"
    sheets_dir.mkdir(exist_ok=True)
    for station in stations:
        cases = [r for r in cohort_rows if r["site"] == station]
        assisting = [
            r
            for r in cohort_rows
            if r.get("exam_submitting_site") == station and r["site"] != station
        ]
        sheet = {
            "site": station,
            "case_count": len(cases),
            "outcome_counts": _counts(cases),
            "cases": sorted(
                [
                    {
                        "episode": r["episode"],
                        "person": r["person"],
                        "period": r["period"],
                        "functional_item": r["functional_item"],
                        "severity": r["severity"],
                        "outcome": r["outcome"],
                        "reason": r["outcome_reason"],
                        "selected_exam": r["selected_exam"],
                        "exam_submitting_site": r["exam_submitting_site"],
                        "calibration_paths": r["calibration"]["paths"]
                        if r.get("calibration")
                        else [],
                        "window_exam_ids": r["window_exam_ids"],
                        "event_ids": r["event_ids"],
                    }
                    for r in cases
                ],
                key=lambda r: r["episode"],
            ),
            "comparisons": [c for c in comparisons if c["site"] == station],
            "queue_owned": [q for q in queue if q["responsible_site"] == station],
            "queue_assisting": [
                q for q in queue if station in q["assisting_sites"]
            ],
            "transferred_cases_submitted_here": [
                {
                    "episode": r["episode"],
                    "responsible_site": r["site"],
                    "selected_exam": r["selected_exam"],
                    "outcome": r["outcome"],
                }
                for r in assisting
            ],
            "prior_actions_touching_site": [
                r for r in reconciled if r["responsible_site"] == station
            ],
        }
        write_json(sheets_dir / f"{station}.json", sheet)


def _counts(rows):
    counts = {}
    for row in rows:
        counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
    return dict(sorted(counts.items()))


def decide_scope(prior_scope_path: Path, current_scope_path: Path):
    prior_scope = json.loads(Path(prior_scope_path).read_text(encoding="utf-8"))
    current_scope = json.loads(Path(current_scope_path).read_text(encoding="utf-8"))
    return guard_scope_change(prior_scope, current_scope)
