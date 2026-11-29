"""Benchmark command: run the systems on the bundles, score every run, write the report.

    uv run python -m evaluation.benchmark --fake --bundles dev            # free dry run (fake models)
    uv run python -m evaluation.benchmark --bundles dev --systems B,M-S --repeats 1 --yes
    uv run python -m evaluation.benchmark --bundles dev --systems B-H,M-H --max-spend 1.5 --yes  # Haiku pair
    uv run python -m evaluation.benchmark --bundles test,scale --yes      # the real benchmark
    uv run python -m evaluation.benchmark --eval-id <id> --report-only    # rebuild the report

Run from the repository root. Real runs need ANTHROPIC_API_KEY (in .env) and cost money:
the command prints how many runs it will start and refuses without ``--yes``.

Each run goes through ``core.runner.run_recorded`` (the same path as the CLI and the API), so
the agent only gets the bundle's ``inputs/`` folder and the first plan is auto-approved. Run
folders (trace, plans, meta, score.json) go to ``results/<eval_id>/run_folders/``, one record
per planned run to ``results/<eval_id>/runs/``, and the report (summary.json, runs.csv,
charts) to ``results/<eval_id>/``, where the API's Evaluation page reads it.

Bundle sets: ``test`` = the 18 test bundles, ``dev`` = the 10 dev_ bundles, ``scale`` = the
1/3/5-order bundles (reported in the scalability section), or bundle names. ``--human DIR``
scores the human baseline workbooks in DIR (evaluation/human/human_plan_template.xlsx).

Systems: B, M-S and M-mix (the default set), plus the low-cost pair B-H and M-H, where the
baseline and every multi-agent step run on Haiku 5.5, so both systems use the same model.

Stopping and running the same command again resumes: completed runs and final failures are
kept; crashes, stub-tool runs, model/API errors and infrastructure failures are retried
(``--retry-failed`` retries every failed run). Infrastructure failures (no API credit, bad key,
network) are left out of the report's means, and two in a row stop the command.
``--max-spend`` stops starting new runs once this results folder has cost that many dollars.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from evaluation._core import PROJECT_DIR, ensure_project_on_path, schemas
from evaluation.plan_scoring import score_run, score_run_dir
from evaluation.report import generate_report
from evaluation.run_benchmark import DEFAULT_SYSTEMS, SYSTEMS, SystemSpec, execute_benchmark

REPO_DIR = PROJECT_DIR.parent
BUNDLES_DIR = PROJECT_DIR / "data" / "bundles"
RESULTS_DIR = REPO_DIR / "results"

log = logging.getLogger("evaluation.benchmark")

LIMITATIONS = [
    "All bundles are synthetic, generated in 3 ERP styles (Odoo, SAP Business One, Tally); "
    "results show performance on this data, not on real factory documents.",
    "pqs (scoring v2) is Q2-Q7 (weight 80) minus 2 points per false flag, 2 per suggested PO that "
    "covers no shortage or orders more than 1.5x the shortfall, and 1 per flag sent to a human that "
    "the key's plan resolves; the same for every system. Q2, Q4 and Q7 are F1 scores (extra rows, "
    "POs and flags cost), a run with more than 3 false flags or a missed planted conflict does not "
    "pass, so raising extra flags never pays. A flag's evidence counts only when it cites a document the key cites. Q1 "
    "(extraction F1) is reported separately for the multi-agent systems only, because the "
    "single-agent baseline produces no separate extraction; pqs_with_q1 is the full 95-weight score.",
    "A failed run counts as pqs 0 and does not pass.",
    "The first plan is approved automatically; human review time is not part of latency.",
    "Schedule feasibility checks work-centre overlaps, downtime and material readiness. Material "
    "readiness dates come from the reference solver. A plan validator built from the hidden truth "
    "also fails a plan that does not plan each customer PO in full, skips a routing step, gives an "
    "operation less than 90% of its standard time inside the 08:00-19:00 window on working days, "
    "or claims a finish or lateness its operations do not show. Within an operation, shift hours "
    "and overtime limits are not re-checked.",
    "A work order that finishes earlier than the answer key and on time is not penalised (the key "
    "comes from a simple greedy solver).",
    "Model output is not deterministic; systems with 3 repeats are averaged per bundle.",
]


# --- bundles ---------------------------------------------------------------------------------

def _manifest(bundle: Path) -> dict[str, Any]:
    path = bundle / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def select_bundles(spec: str, root: Path = BUNDLES_DIR) -> list[Path]:
    all_bundles = sorted(p for p in root.iterdir() if p.is_dir() and (p / "inputs").is_dir())
    chosen: list[Path] = []
    for part in [s.strip() for s in spec.split(",") if s.strip()]:
        if part == "test":
            chosen += [p for p in all_bundles if not p.name.startswith(("dev_", "scale_"))]
        elif part == "dev":
            chosen += [p for p in all_bundles if p.name.startswith("dev_")]
        elif part == "scale":
            chosen += [p for p in all_bundles if p.name.startswith("scale_")]
        else:
            path = root / part
            if not (path / "inputs").is_dir():
                raise SystemExit(f"unknown bundle or set: {part}")
            chosen.append(path)
    unique = sorted({p.resolve(): p for p in chosen}.values(), key=lambda p: p.name)
    if not unique:
        raise SystemExit("no bundles selected")
    return unique


def select_systems(spec: str | None, repeats: int | None) -> list[SystemSpec]:
    systems = [s for s in SYSTEMS if s.system_id in DEFAULT_SYSTEMS]
    if spec:
        wanted = [s.strip() for s in spec.split(",") if s.strip()]
        unknown = set(wanted) - {s.system_id for s in SYSTEMS}
        if unknown:
            raise SystemExit(f"unknown system(s): {', '.join(sorted(unknown))}")
        systems = [s for s in SYSTEMS if s.system_id in wanted]
    if repeats is not None:
        systems = [SystemSpec(s.system_id, s.mode, s.model_profile, repeats) for s in systems]
    return systems


# --- runner and evaluator adapters ----------------------------------------------------------

def make_runner(run_folders: Path, *, fake: bool = False):
    """The adapter ``execute_benchmark`` calls: one recorded run through core.runner."""
    ensure_project_on_path()
    from core import runner as core_runner
    from core import tracing

    def run(run_id: str, bundle_dir: Path, config: Mapping[str, Any]) -> dict[str, Any]:
        attempt, folder_id = 1, run_id
        while (run_folders / folder_id).exists():  # a retry gets a fresh folder
            attempt += 1
            folder_id = f"{run_id}__a{attempt}"
        run_config = schemas.RunConfig(mode=config["mode"], model_profile=config["model_profile"],
                                       auto_approve=True, budget=schemas.Budget(**config["budget"]),
                                       seed=config.get("seed"))
        uninstall = None
        if fake:
            key = json.loads((Path(bundle_dir) / "extraction_key.json").read_text(encoding="utf-8"))
            if config["mode"] == "baseline":
                from baseline import fakes
            else:
                from multi_agent import fakes
            fakes.install(extraction_key=key)
            uninstall = fakes.uninstall
        try:
            result, run_dir = core_runner.run_recorded(Path(bundle_dir), run_config,
                                                       runs_root=run_folders, run_id=folder_id)
        finally:
            if uninstall:
                uninstall()
        events = [e.model_dump(mode="json") for e in tracing.read_trace(run_dir)]
        return {
            "status": "completed" if result.status == "completed" else "failed",
            "trace_events": events,
            "plan": result.plan.model_dump(mode="json") if result.plan else None,
            "error": result.error.model_dump() if result.error else None,
            "run_dir": str(run_dir),
        }

    return run


def evaluator(result: Mapping[str, Any], bundle_dir: Path) -> dict[str, Any]:
    """Scores a completed run from its folder and writes score.json there."""
    return score_run_dir(Path(result["run_dir"]), bundle_dir)


# --- report rows -----------------------------------------------------------------------------

def report_row(record: Mapping[str, Any], bundle_dir: Path) -> dict[str, Any]:
    manifest = _manifest(bundle_dir)
    trace = record.get("trace") or {}
    score = record.get("score") or {}
    success = record.get("status") == "completed"
    return {
        "run_id": record["run_id"],
        "bundle_id": record["bundle_id"],
        "dataset": record.get("dataset"),
        "system_id": record["system_id"],
        "repeat": record.get("repeat"),
        "scenario": manifest.get("scenario", "?"),
        "mess_level": manifest.get("mess_level", "?"),
        "n_orders": manifest.get("n_orders"),
        "success": success,
        "passed": bool(score.get("passed")) if success else False,
        "pqs": float(score["pqs"]) if success and score.get("pqs") is not None else 0.0,
        "pqs_with_q1": score.get("pqs_with_q1") if success else None,
        "latency_s": trace.get("latency_s"),
        "tokens": trace.get("tokens"),
        "cost_usd": trace.get("cost_usd"),
        "llm_calls": trace.get("llm_calls"),
        "error_code": (record.get("error") or {}).get("code"),
        "checker_verdict": score.get("checker_verdict"),
        "metrics": {METRIC_NAMES[k]: v for k, v in (score.get("metrics") or {}).items() if k in METRIC_NAMES},
    }


def human_rows(folder: Path) -> list[dict[str, Any]]:
    from evaluation.human.human_to_plan import convert_workbook
    rows = []
    for workbook in sorted(folder.glob("*.xlsx")):
        converted = convert_workbook(workbook)
        session = converted["session"]
        bundle = BUNDLES_DIR / str(session["bundle_id"])
        plan = {**converted["plan"], "system_id": "human"}
        score = score_run(plan, bundle)
        rows.append({
            "participant": session.get("participant_id"),
            "bundle_id": session["bundle_id"],
            "workbook": workbook.name,
            "pqs": score["pqs"],
            "passed": score["passed"],
            "minutes": session.get("elapsed_minutes"),
            "hourly_rate_lkr": session.get("hourly_rate"),
            "rate_source": session.get("rate_source"),
            "cost_lkr": session.get("estimated_cost"),
            "metrics": {METRIC_NAMES[k]: v for k, v in score["metrics"].items() if k in METRIC_NAMES},
            "fail_reasons": score["fail_reasons"],
        })
    return rows


METRIC_NAMES = {  # plan_scoring names -> the short names in API.md 4.9 and the UI
    "q1_extraction_f1": "q1", "q2_material_reqs": "q2", "q3_shortage_f1": "q3",
    "q3_shortage_recall": "q3_recall", "q4_suggested_pos": "q4", "q5_schedule_feasibility": "q5",
    "q6_due_dates": "q6", "q7_flag_f1": "q7", "q7_flag_recall": "q7_recall", "q7_flag_precision": "q7_precision",
    "q8_false_flags": "false_flags", "q4_bad_pos": "bad_pos", "over_escalations": "over_escalations",
    "plan_problems": "plan_problems",
}
LABELS = {"B": "Single agent", "M-S": "Multi-agent (all Sonnet)", "M-mix": "Multi-agent (mixed models)",
          "B-H": "Single agent (Haiku)", "M-H": "Multi-agent (all Haiku)"}


def system_metadata(system: SystemSpec, *, fake: bool = False) -> dict[str, Any]:
    ensure_project_on_path()
    from core import models
    agents = ("agent",) if system.mode == "baseline" else ("intake", "planner", "checker")
    used = {a: "fake" if fake else models.model_for(a, system.model_profile, system.mode).model_id for a in agents}
    return {"system_id": system.system_id, "label": LABELS.get(system.system_id, system.system_id),
            "mode": system.mode, "model_profile": system.model_profile, "repeats": system.repeats,
            "models": used}


def write_report(eval_id: str, records: Sequence[Mapping[str, Any]], bundle_dirs: Mapping[str, Path], *,
                 systems: Sequence[SystemSpec], config: Mapping[str, Any], fake: bool,
                 human: Sequence[Mapping[str, Any]] = ()) -> Path:
    all_rows = [report_row(r, bundle_dirs[r["bundle_id"]]) for r in records]
    # A run the API never served (no credit, bad key, network) says nothing about the system.
    rows = [r for r in all_rows if r["error_code"] != "infrastructure"]
    n_infra = len(all_rows) - len(rows)
    main = [r for r in rows if not r["bundle_id"].startswith("scale_")]
    scale = [r for r in rows if r["bundle_id"].startswith("scale_")]
    metadata = [system_metadata(s, fake=fake) for s in systems]
    reported = {r["system_id"] for r in (main or scale)}
    limitations = list(LIMITATIONS)
    if n_infra:
        limitations.append(f"{n_infra} run(s) failed because the API could not be used (credit, key or network) "
                           "and are left out of the means until they are run again.")
    if fake:
        limitations.insert(0, "MOCK: fake models fed from the extraction key; these numbers test the "
                              "pipeline only and say nothing about the systems.")
    done = sum(r["success"] for r in all_rows)
    status = "complete" if all(rec.get("status") == "completed" for rec in records) else "running"
    out = generate_report(eval_id, main or scale, RESULTS_DIR, config={**config, "completed_runs": done,
                                                                       "planned_runs": len(all_rows),
                                                                       "infrastructure_failures": n_infra},
                          system_metadata=[m for m in metadata if m["system_id"] in reported],
                          scalability=[r for r in scale if r["n_orders"] in (1, 3, 5)],
                          human=human, data_label="mock" if fake else "measured",
                          status=status, limitations=limitations)
    return out


# --- command ---------------------------------------------------------------------------------

def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run, score and report the benchmark.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--bundles", default="test", help="test, dev, scale and/or bundle names, comma-separated")
    ap.add_argument("--systems", help="B, M-S, M-mix, B-H and/or M-H, comma-separated (default: B,M-S,M-mix)")
    ap.add_argument("--repeats", type=int, help="override repeats per system (default B 3, M-S 3, M-mix 1)")
    ap.add_argument("--eval-id", help="results folder name (default: eval_<date>_<time>, or fake_...)")
    ap.add_argument("--fake", action="store_true", help="fake models, no API key, dev bundles only")
    ap.add_argument("--yes", action="store_true", help="confirm that real (paid) runs may start")
    ap.add_argument("--retry-failed", action="store_true", help="also retry runs that failed for the agent's own reasons")
    ap.add_argument("--report-only", action="store_true", help="rebuild the report from saved records")
    ap.add_argument("--human", type=Path, help="folder of completed human baseline workbooks to score")
    ap.add_argument("--max-tokens", type=int, help="per-run token budget for every system (default 1,500,000)")
    ap.add_argument("--max-spend", type=float, help="stop starting runs once this results folder has cost this many USD")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        from dotenv import load_dotenv
        load_dotenv(REPO_DIR / ".env")
    except ImportError:
        pass

    bundles = select_bundles(args.bundles)
    systems = select_systems(args.systems, args.repeats)
    eval_id = args.eval_id or f"{'fake' if args.fake else 'eval'}_{datetime.now():%Y%m%d_%H%M%S}"
    out_dir = RESULTS_DIR / eval_id
    bundle_dirs = {b.name: b for b in bundles}
    n_runs = len(bundles) * sum(s.repeats for s in systems)

    if args.fake and any(not b.name.startswith("dev_") for b in bundles):
        raise SystemExit("--fake only runs on dev bundles (the fakes read the extraction key)")
    if not args.fake and not args.report_only:
        if not os.getenv("ANTHROPIC_API_KEY"):
            raise SystemExit("ANTHROPIC_API_KEY is not set (put it in .env), or use --fake")
        if not args.yes:
            print(f"This starts up to {n_runs} real runs ({len(bundles)} bundles x "
                  f"{', '.join(f'{s.system_id} x{s.repeats}' for s in systems)}) into {out_dir}.\n"
                  "They cost money. Run a small slice first (e.g. --bundles dev --repeats 1), "
                  "then add --yes to start.")
            return 1

    budget = schemas.Budget(**({"max_tokens": args.max_tokens} if args.max_tokens else {}))
    config = {"bundles": [b.name for b in bundles], "systems": [s.__dict__ for s in systems],
              "fake": args.fake, "eval_id": eval_id, "budget": budget.model_dump(),
              "max_spend_usd": args.max_spend}
    if args.report_only:
        records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((out_dir / "runs").glob("*.json"))]
        records = [r for r in records if r["bundle_id"] in bundle_dirs] or records
        missing = {r["bundle_id"] for r in records} - set(bundle_dirs)
        bundle_dirs.update({name: BUNDLES_DIR / name for name in missing})
    else:
        print(f"{n_runs} runs planned -> {out_dir}")
        records = execute_benchmark(bundles, out_dir, make_runner(out_dir / "run_folders", fake=args.fake),
                                    evaluator=evaluator, systems=systems, dry_run_only=args.fake,
                                    retry_failed=args.retry_failed, budget=budget,
                                    max_spend_usd=args.max_spend)
    if not records:
        raise SystemExit(f"no run records in {out_dir}")
    human = human_rows(args.human) if args.human else []
    report_dir = write_report(eval_id, records, bundle_dirs, systems=systems, config=config,
                              fake=args.fake, human=human)

    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    print(f"\nReport: {report_dir}")
    for system in summary["overall"]:
        cost = system.get("cost_mean_usd")
        print(f"  {system['system_id']:6} runs {system['n_runs']:3}  pqs {system['pqs_mean'] or 0:5.1f}  "
              f"pass {system['pass_rate']:.0%}  success {system['run_success_rate']:.0%}  "
              f"median {system['latency_median_s'] or 0:.0f} s  "
              f"cost ${cost if cost is not None else 0:.4f}/run")
    if not args.report_only:
        from evaluation.run_benchmark import spent_usd
        print(f"  spent so far in {eval_id}: ${spent_usd(out_dir):.2f}")
    if len(records) < n_runs and not args.report_only:
        print(f"  {n_runs - len(records)} run(s) not started (spend limit or API outage); run the same command again to resume.")
    failed = [r for r in records if r.get("status") != "completed"]
    if failed:
        print(f"  {len(failed)} failed run(s); run the same command again to retry crashes and API errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
