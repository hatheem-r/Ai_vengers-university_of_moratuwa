"""Restartable benchmark orchestration.

``execute_benchmark`` accepts an injected adapter with this temporary shape::

    runner(run_id, bundle_dir, config) -> {
        "status": "completed" | "failed",
        "trace_events": [...],
        "plan": ...,
        "error": ...,
    }

The adapter can call Hatheem's future ``start_run``. It receives the bundle
directory because that is the agreed runner contract; the runner remains
responsible for exposing only ``inputs/`` to agents. This module never reads or
passes answer keys to the runner. A separate evaluator callback may score the
completed result after execution.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any

from evaluation._core import schemas as core_schemas
from evaluation._core import tracing as core_tracing


log = logging.getLogger("evaluation.benchmark")


# The one budget definition both systems run under (core/schemas.py), re-exported here so
# the benchmark can never check a different limit than the runner enforces.
Budget = core_schemas.Budget


@dataclass(frozen=True)
class SystemSpec:
    system_id: str
    mode: str
    model_profile: str
    repeats: int


SYSTEMS = (
    SystemSpec("B", "baseline", "sonnet", 3),
    SystemSpec("M-S", "multi_agent", "sonnet", 3),
    SystemSpec("M-mix", "multi_agent", "mix", 1),
    # Low-cost pair: the baseline and the multi-agent system on the same model (Haiku 5.5).
    SystemSpec("B-H", "baseline", "haiku", 3),
    SystemSpec("M-H", "multi_agent", "haiku", 3),
)
DEFAULT_SYSTEMS = ("B", "M-S", "M-mix")
DEFAULT = tuple(s for s in SYSTEMS if s.system_id in DEFAULT_SYSTEMS)  # what runs when no system is named


# Failures that say nothing about the system, so a resumed benchmark runs them again.
RETRYABLE_ERRORS = frozenset({"benchmark_adapter_error", "stub_tool_used", "model_error", "infrastructure"})
# After this many infrastructure failures in a row (no credit, bad key, network down) the
# benchmark stops: every further run would fail the same way and cost a little each time.
MAX_INFRA_IN_A_ROW = 2


def planned_runs(bundle_dirs: Sequence[Path], *, base_seed: int = 0, systems: Sequence[SystemSpec] = DEFAULT) -> list[dict[str, Any]]:
    if not bundle_dirs:
        raise ValueError("At least one bundle is required.")
    if len({path.name for path in bundle_dirs}) != len(bundle_dirs):
        raise ValueError("Bundle directory names must be unique.")
    plans: list[dict[str, Any]] = []
    for bundle in sorted(bundle_dirs, key=lambda path: path.name):
        if bundle.name.startswith("dev_"):
            dataset = "development"
        else:
            dataset = "test"
        for system in systems:
            if system.repeats < 1:
                raise ValueError("System repeats must be positive.")
            for repeat in range(1, system.repeats + 1):
                seed = base_seed + repeat - 1
                run_id = f"{bundle.name}__{system.system_id}__r{repeat}__s{seed}"
                plans.append(
                    {
                        "run_id": run_id,
                        "bundle_id": bundle.name,
                        "bundle_dir": bundle,
                        "dataset": dataset,
                        "system_id": system.system_id,
                        "mode": system.mode,
                        "model_profile": system.model_profile,
                        "repeat": repeat,
                        "seed": seed,
                    }
                )
    return plans


def summarize_trace(events: object) -> dict[str, Any]:
    """Run metrics from a trace, computed by core.tracing.summarize (the same numbers the
    CLI and meta.json show). Events may be TraceEvent objects or their JSON dicts.

    ``latency_s`` is the run's completion time: first to last event, minus any time spent
    waiting for a human (``active_seconds``)."""
    summary = core_tracing.summarize(_trace_events(events))
    summary["latency_s"] = summary["active_seconds"]
    return summary


def _trace_events(events: object) -> list[Any]:
    if isinstance(events, (str, bytes)) or not isinstance(events, Sequence):
        raise ValueError("trace_events must be a sequence.")
    parsed = []
    for index, event in enumerate(events):
        if isinstance(event, core_schemas.TraceEvent):
            parsed.append(event)
            continue
        if not isinstance(event, Mapping):
            raise ValueError(f"trace_events[{index}] must be a trace event or a mapping.")
        try:
            parsed.append(core_schemas.TraceEvent.model_validate(event))
        except ValueError as exc:
            raise ValueError(f"trace_events[{index}] is not a valid trace event: {exc}") from exc
    return parsed


def stub_tool_calls(events: object) -> list[str]:
    """Names of tools that ran as stubs in a trace (multi_agent/tools.py marks these
    `tool_call` events with payload.stub = true). A run with any stub call is invalid."""
    if isinstance(events, (str, bytes)) or not isinstance(events, Sequence):
        raise ValueError("trace_events must be a sequence.")
    stubs: list[str] = []
    for event in events:
        if isinstance(event, core_schemas.TraceEvent):
            event = event.model_dump(mode="json")
        if not isinstance(event, Mapping) or event.get("type") != "tool_call":
            continue
        payload = event.get("payload")
        if isinstance(payload, Mapping):
            used_stub = payload.get("stub") is True
        else:  # payload moved out of the trace: fall back to the summary marker
            used_stub = "(stub)" in str(event.get("summary") or "")
        if used_stub:
            stubs.append(str(event.get("tool") or "unknown"))
    return stubs


def _load_record(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Invalid benchmark record: {path}")
    return value


def _save_record(path: Path, record: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    temporary.replace(path)


def execute_benchmark(
    bundle_dirs: Sequence[Path],
    output_dir: Path,
    runner: Callable[[str, Path, Mapping[str, Any]], Mapping[str, Any]],
    *,
    evaluator: Callable[[Mapping[str, Any], Path], Mapping[str, Any]] | None = None,
    budget: Budget = Budget(),
    base_seed: int = 0,
    systems: Sequence[SystemSpec] = DEFAULT,
    dry_run_only: bool = False,
    retry_failed: bool = False,
    max_spend_usd: float | None = None,
) -> list[dict[str, Any]]:
    """Execute or resume benchmark plans and return one current row per run.

    On resume, completed runs are kept. A failed run is retried when its error code is in
    ``RETRYABLE_ERRORS`` (a crash of the adapter, a stub tool, an API/model error) and kept
    as a final result otherwise (e.g. schema_invalid, budget_exceeded), because those are the
    system's own outcomes. ``retry_failed=True`` retries every failed run.

    ``max_spend_usd`` stops starting new runs once the runs recorded in ``output_dir`` (every
    attempt, including earlier sessions) have cost that much. The benchmark also stops after
    ``MAX_INFRA_IN_A_ROW`` infrastructure failures in a row. Runs not started are left out of
    the returned rows; running the same command again resumes them."""
    plans = planned_runs(bundle_dirs, base_seed=base_seed, systems=systems)
    if dry_run_only and any(plan["dataset"] != "development" for plan in plans):
        raise ValueError("dry_run_only accepts only dev_ bundles.")
    rows: list[dict[str, Any]] = []
    spent = spent_usd(output_dir)
    infra_in_a_row = 0
    for plan in plans:
        record_path = output_dir / "runs" / f"{plan['run_id']}.json"
        record = _load_record(record_path) or {
            key: value for key, value in plan.items() if key != "bundle_dir"
        } | {"attempts": []}
        if record.get("status") == "completed" or (
                record.get("status") == "failed" and not retry_failed
                and (record.get("error") or {}).get("code") not in RETRYABLE_ERRORS):
            rows.append(record)
            continue
        if max_spend_usd is not None and spent >= max_spend_usd:
            log.warning("spend limit reached ($%.2f of $%.2f); not starting %s or later runs",
                        spent, max_spend_usd, plan["run_id"])
            break
        if infra_in_a_row >= MAX_INFRA_IN_A_ROW:
            log.warning("%d infrastructure failures in a row (API credit, key or network); stopping "
                        "before %s. Fix the cause and run the same command again.", infra_in_a_row, plan["run_id"])
            break

        config = {
            "mode": plan["mode"],
            "model_profile": plan["model_profile"],
            "auto_approve": True,
            "budget": budget.model_dump(),
            "seed": plan["seed"],
        }
        started = perf_counter()
        started_at = datetime.now(timezone.utc).isoformat()
        try:
            result = runner(plan["run_id"], plan["bundle_dir"], config)
            if not isinstance(result, Mapping):
                raise ValueError("Runner adapter must return a mapping.")
            trace = summarize_trace(result.get("trace_events"))
            stubs = stub_tool_calls(result.get("trace_events"))
            elapsed = perf_counter() - started
            budget_failures = []
            if trace["llm_calls"] > budget.max_llm_calls:
                budget_failures.append("max_llm_calls")
            if trace["tokens"] > budget.max_tokens:
                budget_failures.append("max_tokens")
            if elapsed > budget.max_seconds:
                budget_failures.append("max_seconds")
            status = result.get("status")
            if status not in {"completed", "failed"}:
                raise ValueError("Runner status must be completed or failed.")
            error = result.get("error")
            if budget_failures:
                status = "failed"
                error = {"code": "budget_exceeded", "limits": budget_failures}
            if stubs:
                status = "failed"
                error = {
                    "code": "stub_tool_used",
                    "tools": sorted(set(stubs)),
                    "message": "A stub tool ran instead of the real one; this run is not valid "
                               "for the benchmark and will be retried on the next resume.",
                }
                log.warning("%s refused: stub tool(s) used: %s", plan["run_id"], ", ".join(sorted(set(stubs))))
            score = None
            if status == "completed" and evaluator is not None:
                score = dict(evaluator(result, plan["bundle_dir"]))
            attempt = {
                "attempt": len(record["attempts"]) + 1,
                "started_at": started_at,
                "status": status,
                "error": error,
                "wall_time_s": elapsed,
                "trace": trace,
                "score": score,
            }
        except Exception as exc:
            attempt = {
                "attempt": len(record["attempts"]) + 1,
                "started_at": started_at,
                "status": "failed",
                "error": {"code": "benchmark_adapter_error", "message": f"{type(exc).__name__}: {exc}"},
                "wall_time_s": perf_counter() - started,
                "trace": None,
                "score": None,
            }
        spent += float((attempt.get("trace") or {}).get("cost_usd") or 0.0)
        infra = (attempt.get("error") or {}).get("code") == "infrastructure"
        infra_in_a_row = infra_in_a_row + 1 if infra else 0
        record["attempts"].append(attempt)
        record.update({"status": attempt["status"], "error": attempt["error"], "trace": attempt["trace"], "score": attempt["score"]})
        _save_record(record_path, record)
        rows.append(record)
    return rows


def spent_usd(output_dir: Path) -> float:
    """What the runs recorded in ``output_dir`` have cost so far, every attempt included."""
    total = 0.0
    for path in sorted((Path(output_dir) / "runs").glob("*.json")):
        record = _load_record(path) or {}
        for attempt in record.get("attempts") or []:
            total += float((attempt.get("trace") or {}).get("cost_usd") or 0.0)
    return total
