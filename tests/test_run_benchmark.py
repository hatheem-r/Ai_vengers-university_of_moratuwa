from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evaluation.run_benchmark import (Budget, SystemSpec, execute_benchmark, planned_runs, stub_tool_calls,
                                      summarize_trace)


def _event(type_, seq, seconds=0.0, **fields):
    """A trace event as core.tracing.TraceWriter writes it (JSON form)."""
    ts = datetime(2026, 12, 7, 8, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))) + timedelta(seconds=seconds)
    return {"run_id": "r", "seq": seq, "ts": ts.isoformat(), "type": type_, **fields}


def test_project_plan_has_126_runs_for_18_bundles():
    bundles = [Path(f"A_S{index}_clean") for index in range(18)]
    plans = planned_runs(bundles, base_seed=7)
    assert len(plans) == 126
    assert {(plan["system_id"], plan["repeat"]) for plan in plans} >= {("B", 3), ("M-S", 3), ("M-mix", 1)}


def test_trace_summary_uses_actual_trace_fields():
    summary = summarize_trace([
        _event("run_start", 1),
        _event("llm_call", 2, 0.5, agent="planner", input_tokens=100, output_tokens=20, cost_usd=0.01, latency_ms=500),
        _event("tool_call", 3, 0.6, agent="planner", tool="mrp_tool", latency_ms=100),
        _event("run_end", 4, 0.6),
    ])
    assert {key: summary[key] for key in ("llm_calls", "input_tokens", "output_tokens", "tokens", "cost_usd", "latency_s")} == {
        "llm_calls": 1, "input_tokens": 100, "output_tokens": 20, "tokens": 120, "cost_usd": 0.01, "latency_s": 0.6}
    assert summary["tool_calls"] == 1


def test_trace_summary_rejects_malformed_events():
    with pytest.raises(ValueError, match="trace_events\\[0\\]"):
        summarize_trace([{"type": "llm_call", "input_tokens": 100}])
    with pytest.raises(ValueError, match="sequence"):
        summarize_trace("not a trace")


def test_benchmark_budget_is_the_runner_budget():
    from evaluation._core import schemas
    assert Budget is schemas.Budget


def test_benchmark_is_restartable_and_skips_completed_runs(tmp_path):
    calls = []
    bundle = tmp_path / "dev_A_S1_clean"
    bundle.mkdir()

    def runner(run_id, bundle_dir, config):
        calls.append((run_id, bundle_dir, config))
        return {"status": "completed", "trace_events": [], "plan": {}}

    systems = [SystemSpec("B", "baseline", "sonnet", 1)]
    first = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems, dry_run_only=True)
    second = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems, dry_run_only=True)
    assert len(calls) == 1
    assert first == second
    assert calls[0][2]["auto_approve"] is True
    assert "answer_key" not in calls[0][2]


def test_failed_run_is_recorded_and_retried(tmp_path):
    bundle = tmp_path / "dev_A"
    bundle.mkdir()
    attempts = 0

    def runner(*args):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("crash")
        return {"status": "completed", "trace_events": []}

    systems = [SystemSpec("B", "baseline", "sonnet", 1)]
    first = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems)
    second = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems)
    assert first[0]["status"] == "failed"
    assert second[0]["status"] == "completed"
    assert len(second[0]["attempts"]) == 2


def test_budget_overrun_is_a_visible_failure(tmp_path):
    bundle = tmp_path / "dev_A"
    bundle.mkdir()

    def runner(*args):
        return {"status": "completed",
                "trace_events": [_event("llm_call", 1, agent="agent", input_tokens=11, output_tokens=0)]}

    row = execute_benchmark(
        [bundle], tmp_path / "out", runner,
        systems=[SystemSpec("B", "baseline", "sonnet", 1)],
        budget=Budget(max_tokens=10),
    )[0]
    assert row["status"] == "failed"
    assert row["error"] == {"code": "budget_exceeded", "limits": ["max_tokens"]}


def test_test_bundles_cannot_be_used_in_development_dry_run(tmp_path):
    with pytest.raises(ValueError, match="dev_"):
        execute_benchmark([tmp_path / "A_S1_clean"], tmp_path / "out", lambda *args: {}, dry_run_only=True)


def test_null_trace_fields_from_real_traces_count_as_zero():
    # TraceWriter leaves token/cost fields null on non-LLM events.
    summary = summarize_trace([
        _event("run_start", 1, input_tokens=None, output_tokens=None, cost_usd=None, latency_ms=None),
        _event("llm_call", 2, agent="planner", input_tokens=10, output_tokens=5, cost_usd=0.001, latency_ms=200),
    ])
    assert summary["llm_calls"] == 1 and summary["tokens"] == 15


def test_stub_tool_calls_are_found_in_payload_or_summary():
    events = [
        {"type": "tool_call", "tool": "mrp_tool", "payload": {"stub": False}},
        {"type": "tool_call", "tool": "schedule_tool", "payload": {"stub": True, "stub_reason": "WOP_STUB_TOOLS=1"}},
        {"type": "tool_call", "tool": "rule_check", "payload": None, "summary": "rule_check (stub): 0 violation(s)"},
        {"type": "llm_call", "payload": {"stub": True}},
    ]
    assert stub_tool_calls(events) == ["schedule_tool", "rule_check"]


def test_run_that_used_a_stub_tool_is_refused_logged_and_retried(tmp_path, caplog):
    bundle = tmp_path / "dev_A"
    bundle.mkdir()
    attempts = 0

    def runner(*args):
        nonlocal attempts
        attempts += 1
        stub = attempts == 1
        return {"status": "completed", "plan": {},
                "trace_events": [_event("tool_call", 1, agent="planner", tool="schedule_tool", payload={"stub": stub})]}

    scored = []
    systems = [SystemSpec("M-S", "multi_agent", "sonnet", 1)]
    with caplog.at_level("WARNING", logger="evaluation.benchmark"):
        first = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems,
                                  evaluator=lambda result, path: scored.append(1) or {"pqs": 1})[0]
    assert first["status"] == "failed"
    assert first["error"]["code"] == "stub_tool_used" and first["error"]["tools"] == ["schedule_tool"]
    assert first["score"] is None and not scored          # never scored
    assert "stub tool(s) used: schedule_tool" in caplog.text

    second = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems)[0]
    assert second["status"] == "completed" and len(second["attempts"]) == 2
