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
    assert [b.name for b in benchmark.select_bundles("dev")] == ["dev_A_S1_clean", "dev_B_S3_typical", "dev_C_S5_messy"]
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
