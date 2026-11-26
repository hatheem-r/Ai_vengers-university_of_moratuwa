"""Live-mode (MOCK=0) tests for `project/api`: runs go through core.tracing.TraceWriter.

No API key is needed: one test uses the fake models from `multi_agent/fakes.py`, the other
replaces `start_run` with a stub that emits hand-made events.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from project.api import store as store_mod
from project.api.app import create_app

BUNDLE = "dev_A_S1_clean"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    monkeypatch.setattr(store_mod, "_runs_root", lambda: runs_root)
    return TestClient(create_app(mock=False))


def _wait(client: TestClient, run_id: str, statuses: set[str], timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/v1/runs/{run_id}")
        assert res.status_code == 200, res.text  # never a half-written meta.json
        body = res.json()
        if body["status"] in statuses:
            return body
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not reach {statuses}: {body}")


def _trace(client: TestClient, run_id: str) -> list[dict]:
    res = client.get(f"/api/v1/runs/{run_id}/trace")
    assert res.status_code == 200
    body = res.json()
    return body["events"] if isinstance(body, dict) else body


def test_fake_multi_agent_run_is_traced_by_trace_writer(client: TestClient) -> None:
    store_mod._ensure_project_on_path()
    from multi_agent import fakes  # rooted at project/, like the backends

    bundle = store_mod.PROJECT_DIR / "data" / "bundles" / BUNDLE
    fakes.install(extraction_key=json.loads((bundle / "extraction_key.json").read_text()))
    try:
        res = client.post("/api/v1/runs", json={"bundle_id": BUNDLE, "mode": "multi_agent",
                                                "model_profile": "mix"})
        assert res.status_code == 202, res.text
        run_id = res.json()["run_id"]
        meta = _wait(client, run_id, {"awaiting_approval", "failed"})
        assert meta["status"] == "awaiting_approval", (meta.get("error"), [s.get("detail") for s in meta["steps"]])

        events = _trace(client, run_id)
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        llm_calls = [e for e in events if e["type"] == "llm_call"]
        assert llm_calls and meta["metrics"]["llm_calls"] == len(llm_calls)
        assert {"intake", "planner", "checker"} <= {e["agent"] for e in events}

        res = client.post(f"/api/v1/runs/{run_id}/approval", json={"decision": "approve"})
        assert res.status_code == 202, res.text
        time.sleep(0.5)  # the runner's resume runs in the background
        events_after = _trace(client, run_id)
        assert [e["seq"] for e in events_after] == list(range(1, len(events_after) + 1))
        assert len(events_after) > len(events)  # resume appended, numbering continued
        assert _wait(client, run_id, {"completed"})["status"] == "completed"

        res = client.get(f"/api/v1/runs/{run_id}/score")  # evaluation.plan_scoring on the run folder
        assert res.status_code == 200, res.text
        score = res.json()
        assert score["run_id"] == run_id and score["bundle_id"] == BUNDLE
        assert score["metrics"]["q1_extraction_f1"] == pytest.approx(1.0)  # Intake extractions from the trace
        assert 0 <= score["pqs"] <= 100 and isinstance(score["passed"], bool)
        assert (store_mod._runs_root() / run_id / "score.json").is_file()
    finally:
        fakes.uninstall()


def test_cost_is_filled_and_spilled_payloads_are_served(client: TestClient,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    store_mod._ensure_project_on_path()
    runner_mod = store_mod.LiveStore._import_runner()
    schemas_mod = store_mod.LiveStore._import_schemas()

    def fake_start_run(run_id, bundle_dir, config, emit):
        def ev(**kw):
            emit(schemas_mod.TraceEvent(run_id=run_id, seq=1, ts=datetime.now(schemas_mod.FACTORY_TZ), **kw))
        ev(type="run_start", summary="start")
        ev(type="llm_call", agent="planner", model="claude-sonnet-5-5",
           input_tokens=100_000, output_tokens=10_000, summary="planner call")
        ev(type="checker_verdict", agent="checker", summary="revise",
           payload={"verdict": "revise", "notes": "x" * 10_000})
        return schemas_mod.RunResult(run_id=run_id, status="failed",
                                     error=schemas_mod.RunError(code="internal", message="stub run"))

    monkeypatch.setattr(runner_mod, "start_run", fake_start_run)
    res = client.post("/api/v1/runs", json={"bundle_id": BUNDLE, "mode": "multi_agent",
                                            "model_profile": "mix"})
    run_id = res.json()["run_id"]
    meta = _wait(client, run_id, {"failed"})

    events = _trace(client, run_id)
    llm = next(e for e in events if e["type"] == "llm_call")
    assert llm["cost_usd"] == pytest.approx(0.30)  # 0.1M x $2 + 0.01M x $10 (Sonnet 5.5)
    assert meta["metrics"]["cost_usd"] == pytest.approx(0.30)

    verdict = next(e for e in events if e["type"] == "checker_verdict")
    assert verdict["payload_ref"] == f"payloads/{verdict['seq']}.json"  # spilled by TraceWriter
    assert verdict["payload"]["verdict"] == "revise"                   # served inline again
    assert meta["revisions"]["checker"] == 1


def test_latest_evaluation_is_the_newest_measured_one(client: TestClient, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "results"
    for eval_id, created, mock in (("eval_old", "2026-11-27T10:00:00+00:00", False),
                                   ("eval_new", "2026-11-28T10:00:00+00:00", False),
                                   ("fake_newest", "2026-11-29T10:00:00+00:00", True)):
        (root / eval_id).mkdir(parents=True)
        (root / eval_id / "summary.json").write_text(json.dumps(
            {"eval_id": eval_id, "created_at": created, "status": "complete", "is_mock": mock, "runs": []}))
    monkeypatch.setattr(store_mod, "_results_root", lambda: root)
    listed = client.get("/api/v1/evaluations").json()
    listed = listed["evaluations"] if isinstance(listed, dict) else listed
    assert [e["eval_id"] for e in listed] == ["fake_newest", "eval_new", "eval_old"]
    assert client.get("/api/v1/evaluations/latest").json()["eval_id"] == "eval_new"
