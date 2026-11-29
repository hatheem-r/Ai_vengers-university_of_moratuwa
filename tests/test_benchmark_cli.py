"""The benchmark command (evaluation/benchmark.py) end to end with fake models."""
from __future__ import annotations

import json

import pytest

from evaluation import benchmark
from evaluation.run_benchmark import SystemSpec, execute_benchmark


@pytest.fixture()
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "RESULTS_DIR", tmp_path / "results")
    return tmp_path / "results"


def test_fake_dry_run_scores_every_run_and_writes_the_api_report(results):
    code = benchmark.main(["--fake", "--bundles", "dev_A_S1_clean,dev_C_S5_messy", "--systems", "B,M-mix",
                           "--repeats", "1", "--eval-id", "dry"])
    assert code == 0
    summary = json.loads((results / "dry" / "summary.json").read_text(encoding="utf-8"))
    assert summary["is_mock"] and summary["limitations"][0].startswith("MOCK")
    assert {s["system_id"] for s in summary["overall"]} == {"B", "M-mix"}
    assert [(p["a"], p["b"]) for p in summary["paired"]] == [("M-mix", "B")]
    systems = {s["system_id"]: s for s in summary["systems"]}
    assert set(systems["M-mix"]["models"]) == {"intake", "planner", "checker"}
    overall = {s["system_id"]: s for s in summary["overall"]}
    assert overall["M-mix"]["metrics"]["q1"] == pytest.approx(1.0)   # short API names
    assert "q1" not in overall["B"]["metrics"]                        # the baseline has no Q1
    assert len(summary["runs"]) == 4 and all(r["success"] for r in summary["runs"])
    folders = list((results / "dry" / "run_folders").iterdir())
    assert len(folders) == 4 and all((f / "score.json").is_file() for f in folders)

    # the report can be rebuilt from the saved records without running anything
    assert benchmark.main(["--fake", "--bundles", "dev", "--eval-id", "dry", "--report-only"]) == 0


def test_fake_runs_are_refused_on_test_bundles(results):
    with pytest.raises(SystemExit, match="dev bundles"):
        benchmark.main(["--fake", "--bundles", "A_S1_clean"])


def test_real_runs_need_yes(results, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-used")
    assert benchmark.main(["--bundles", "test"]) == 1
    out = capsys.readouterr().out
    assert "126 real runs" in out and "--yes" in out
    assert not results.exists()


def test_bundle_sets():
    assert len(benchmark.select_bundles("test")) == 18
    assert [b.name for b in benchmark.select_bundles("dev")] == [
        "dev_A_S1_clean", "dev_A_S1_typical_o5", "dev_A_S6_messy", "dev_A_S7_typical", "dev_B_S3_typical",
        "dev_B_S4_messy", "dev_B_S8_messy", "dev_C_S2_messy", "dev_C_S5_messy", "dev_C_S9_typical"]
    assert len(benchmark.select_bundles("test,scale")) == 21


def test_agent_failures_are_final_but_api_errors_are_retried(tmp_path):
    bundle = tmp_path / "dev_A"
    bundle.mkdir()
    calls = {"n": 0}

    def runner(run_id, bundle_dir, config):
        calls["n"] += 1
        code = "schema_invalid" if run_id.startswith("dev_A__B") else "model_error"
        return {"status": "failed", "trace_events": [], "error": {"code": code, "message": "x"}}

    systems = [SystemSpec("B", "baseline", "sonnet", 1), SystemSpec("M-S", "multi_agent", "sonnet", 1)]
    execute_benchmark([bundle], tmp_path / "out", runner, systems=systems)
    second = execute_benchmark([bundle], tmp_path / "out", runner, systems=systems)
    assert calls["n"] == 3  # only the model_error run ran again
    assert {r["system_id"]: len(r["attempts"]) for r in second} == {"B": 1, "M-S": 2}
    execute_benchmark([bundle], tmp_path / "out", runner, systems=systems, retry_failed=True)
    assert calls["n"] == 5


def test_infrastructure_failures_are_retried_and_stop_the_benchmark(tmp_path):
    bundles = []
    for name in ("dev_A", "dev_B", "dev_C"):
        (tmp_path / name).mkdir()
        bundles.append(tmp_path / name)
    calls = []

    def no_credit(run_id, bundle_dir, config):
        calls.append(run_id)
        return {"status": "failed", "trace_events": [], "error": {"code": "infrastructure", "message": "credit"}}

    systems = [SystemSpec("B-H", "baseline", "haiku", 1), SystemSpec("M-H", "multi_agent", "haiku", 1)]
    rows = execute_benchmark(bundles, tmp_path / "out", no_credit, systems=systems)
    assert len(calls) == 2 and len(rows) == 2  # two in a row, then it stops; the rest are not started
    execute_benchmark(bundles, tmp_path / "out", no_credit, systems=systems)
    assert calls[2:] == calls[:2]  # a resume retries them


def _paid_event(seq, cost):
    return {"run_id": "r", "seq": seq, "ts": f"2026-12-07T08:00:0{seq}+05:30", "type": "llm_call",
            "agent": "agent", "input_tokens": 10, "output_tokens": 1, "cost_usd": cost, "latency_ms": 1}


def test_spend_limit_stops_new_runs_and_counts_earlier_sessions(tmp_path):
    bundles = []
    for name in ("dev_A", "dev_B", "dev_C"):
        (tmp_path / name).mkdir()
        bundles.append(tmp_path / name)
    calls = []

    def paid(run_id, bundle_dir, config):
        calls.append(run_id)
        return {"status": "completed", "trace_events": [_paid_event(1, 0.30)], "plan": None, "error": None}

    systems = [SystemSpec("B-H", "baseline", "haiku", 1)]
    rows = execute_benchmark(bundles, tmp_path / "out", paid, systems=systems, max_spend_usd=0.5)
    assert len(calls) == 2 and len(rows) == 2  # $0.60 spent after two runs, so the third waits
    rows = execute_benchmark(bundles, tmp_path / "out", paid, systems=systems, max_spend_usd=0.5)
    assert len(calls) == 2 and len(rows) == 2  # the earlier $0.60 still counts
    rows = execute_benchmark(bundles, tmp_path / "out", paid, systems=systems, max_spend_usd=1.0)
    assert len(calls) == 3 and len(rows) == 3


def test_haiku_pair_is_selectable_but_not_default():
    assert [s.system_id for s in benchmark.select_systems(None, None)] == ["B", "M-S", "M-mix"]
    assert [(s.system_id, s.model_profile) for s in benchmark.select_systems("B-H,M-H", 3)] == [
        ("B-H", "haiku"), ("M-H", "haiku")]


def test_fake_haiku_pair_runs_and_is_paired(results):
    code = benchmark.main(["--fake", "--bundles", "dev_A_S1_clean", "--systems", "B-H,M-H",
                           "--repeats", "1", "--eval-id", "dry_h", "--max-tokens", "600000"])
    assert code == 0
    summary = json.loads((results / "dry_h" / "summary.json").read_text())
    assert {s["system_id"] for s in summary["overall"]} == {"B-H", "M-H"}
    assert [(p["a"], p["b"]) for p in summary["paired"]] == [("M-H", "B-H")]
    models = {s["system_id"]: s["models"] for s in summary["systems"]}
    assert models["B-H"] == {"agent": "fake"}


def test_infrastructure_runs_are_left_out_of_the_report(results, tmp_path):
    bundle_dirs = {"dev_A_S1_clean": benchmark.BUNDLES_DIR / "dev_A_S1_clean"}
    ok = {"run_id": "a", "bundle_id": "dev_A_S1_clean", "system_id": "B-H", "repeat": 1, "status": "completed",
          "trace": {"latency_s": 1.0, "tokens": 10, "cost_usd": 0.01, "llm_calls": 1},
          "score": {"pqs": 90.0, "passed": True, "metrics": {}}}
    down = {"run_id": "b", "bundle_id": "dev_A_S1_clean", "system_id": "B-H", "repeat": 2, "status": "failed",
            "error": {"code": "infrastructure", "message": "credit"}, "trace": None, "score": None}
    systems = benchmark.select_systems("B-H", 2)
    out = benchmark.write_report("infra", [ok, down], bundle_dirs, systems=systems, config={}, fake=False)
    summary = json.loads((out / "summary.json").read_text())
    (b_h,) = summary["overall"]
    assert b_h["n_runs"] == 1 and b_h["pqs_mean"] == pytest.approx(90.0)
    assert any("could not be used" in x for x in summary["limitations"])
