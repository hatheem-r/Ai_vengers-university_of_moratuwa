"""The run scorer (evaluation/plan_scoring.py) on the real bundles and on fake runs."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from evaluation._core import PROJECT_DIR
from evaluation.plan_scoring import extractions_from_run, match_work_orders, score_run, score_run_dir
from evaluation.score import calculate_pqs

BUNDLES = PROJECT_DIR / "data" / "bundles"
ALL = sorted(p for p in BUNDLES.iterdir() if (p / "answer_key.json").is_file())
DEV_C = BUNDLES / "dev_C_S5_messy"  # supplier delay: WO-001 late, material ready 15 Dec


def _key(bundle: Path) -> dict:
    return json.loads((bundle / "answer_key.json").read_text(encoding="utf-8"))


def key_as_plan(bundle: Path) -> dict:
    """The answer key turned into a valid WorkOrderPlan (the key-only fields removed)."""
    key = _key(bundle)
    plan = {k: v for k, v in key.items() if k not in ("scoring_notes", "ot_work_centres")}
    plan["system_id"] = "M-S"
    plan["suggested_pos"] = [{k: v for k, v in p.items() if k != "expected_usable_date"} for p in key["suggested_pos"]]
    plan["flags"] = [{k: v for k, v in f.items() if k != "required"} for f in key["flags"]]
    return plan


def _extractions(bundle: Path) -> list[dict]:
    return json.loads((bundle / "extraction_key.json").read_text(encoding="utf-8"))["documents"]


@pytest.mark.parametrize("bundle", ALL, ids=[b.name for b in ALL])
def test_every_answer_key_scores_100_against_itself(bundle):
    score = score_run(key_as_plan(bundle), bundle, extractions=_extractions(bundle))
    assert score["pqs"] == pytest.approx(100)
    assert score["pqs_with_q1"] == pytest.approx(100)
    assert score["passed"] and score["fail_reasons"] == []
    assert score["schedule_violations"] == [] and score["missed_flags"] == [] and score["false_flags"] == []


def test_baseline_without_extractions_gets_no_q1_but_the_same_pqs():
    score = score_run(key_as_plan(DEV_C), DEV_C)
    assert score["metrics"]["q1_extraction_f1"] is None and score["pqs_with_q1"] is None
    assert score["pqs"] == pytest.approx(100)


def test_pqs_without_q1_uses_weight_80():
    metrics = {"q1_extraction_f1": 0.0, "q2_material_reqs": 1, "q3_shortage_f1": 1, "q4_suggested_pos": 1,
               "q5_schedule_feasibility": 1, "q6_due_dates": 1, "q7_flag_recall": 0.5}
    assert calculate_pqs(metrics, exclude=("q1_extraction_f1",)) == pytest.approx(100 * 70 / 80)
    assert calculate_pqs(metrics) == pytest.approx(100 * 70 / 95)


def test_work_orders_are_matched_by_content_not_by_id():
    plan = key_as_plan(DEV_C)
    renamed = {"WO-001": "WO-B", "WO-002": "WO-A"}
    for wo in plan["work_orders"]:
        wo["wo_id"] = renamed[wo["wo_id"]]
    for item in plan["material_requirements"]:
        item["for_work_orders"] = [renamed[w] for w in item["for_work_orders"]]
    for item in plan["shortages"]:
        item["affected_work_orders"] = [renamed[w] for w in item["affected_work_orders"]]
    assert match_work_orders(plan["work_orders"], _key(DEV_C)["work_orders"]) == {"WO-B": "WO-001", "WO-A": "WO-002"}
    assert score_run(plan, DEV_C)["pqs"] == pytest.approx(100)


def test_operation_before_material_is_ready_is_a_hard_violation():
    plan = key_as_plan(DEV_C)
    wo = next(w for w in plan["work_orders"] if w["wo_id"] == "WO-001")
    wo["operations"][0]["start"] = "2026-12-09T08:00:00+05:30"  # material is usable from 15 Dec
    score = score_run(plan, DEV_C)
    assert score["metrics"]["q5_schedule_feasibility"] == 0.75
    assert not score["passed"] and "Hard schedule violations detected." in score["fail_reasons"]
    assert score["schedule_violations"][0].startswith("material_unavailable on BLD-01: WO-001")


def _shift(value: str, days: int) -> str:
    return (datetime.fromisoformat(value) - timedelta(days=days)).isoformat()


def test_a_plan_that_beats_the_key_is_not_penalised_on_due_dates():
    plan = key_as_plan(DEV_C)
    wo = next(w for w in plan["work_orders"] if w["wo_id"] == "WO-002")  # key: 19 Dec, 4 days late
    for op in wo["operations"]:  # 9 days earlier: 7-10 Dec, before WO-001 needs the lines
        op.update(start=_shift(op["start"], 9), end=_shift(op["end"], 9))
    wo.update(planned_start=wo["operations"][0]["start"], planned_finish=wo["operations"][-1]["end"],
              is_late=False, days_late=0)
    score = score_run(plan, DEV_C)
    assert score["schedule_violations"] == []
    assert score["details"]["better_than_key"] == ["WO-002"]
    assert score["metrics"]["q6_due_dates"] == 1.0


def test_an_earlier_finish_gets_no_credit_when_the_schedule_is_infeasible():
    plan = key_as_plan(DEV_C)
    wo = next(w for w in plan["work_orders"] if w["wo_id"] == "WO-002")
    for op in wo["operations"]:  # 2 days earlier overlaps WO-001 on BLD-01 (15-16 Dec)
        op.update(start=_shift(op["start"], 1), end=_shift(op["end"], 1))
    wo.update(planned_start=wo["operations"][0]["start"], planned_finish=wo["operations"][-1]["end"])
    score = score_run(plan, DEV_C)
    assert score["schedule_violations"] and score["details"]["better_than_key"] == []


def test_missed_and_false_flags_are_listed():
    plan = key_as_plan(DEV_C)
    plan["flags"] = [f for f in plan["flags"] if f["type"] != "supplier_delay"]
    extra = copy.deepcopy(plan["flags"][0])
    extra.update(flag_id="F9", type="capacity_overload")
    plan["flags"].append(extra)
    score = score_run(plan, DEV_C)
    assert [f["type"] for f in score["missed_flags"]] == ["supplier_delay"]
    assert score["false_flags"] == [{"flag_id": "F9", "type": "capacity_overload"}]
    assert score["metrics"]["q8_false_flags"] == 1 and score["metrics"]["q8_penalty"] == -2


def test_quantities_follow_the_answer_key_rounding():
    plan = key_as_plan(DEV_C)
    for item in plan["material_requirements"]:
        item["required_qty"] = item["required_qty"] + 0.001  # kg to 0.01, pcs rounded up
    plan["material_requirements"] = [i for i in plan["material_requirements"] if i["uom"] != "pcs"]
    assert score_run(plan, DEV_C)["metrics"]["q2_material_reqs"] < 1  # pcs lines removed
    plan = key_as_plan(DEV_C)
    for item in plan["material_requirements"]:
        if item["uom"] != "pcs":
            item["required_qty"] = item["required_qty"] + 0.001
    assert score_run(plan, DEV_C)["metrics"]["q2_material_reqs"] == 1.0


def test_invalid_plan_fails_and_scores_zero():
    plan = key_as_plan(DEV_C)
    plan["work_orders"][0]["unexpected"] = 1
    score = score_run(plan, DEV_C)
    assert not score["passed"] and score["pqs"] == 0
    assert any(reason.startswith("Schema error") for reason in score["fail_reasons"])


@pytest.mark.parametrize("mode", ["multi_agent", "baseline"])
def test_recorded_fake_run_is_scored_from_its_folder(tmp_path, mode):
    from evaluation._core import ensure_project_on_path, schemas
    ensure_project_on_path()
    from core import runner
    if mode == "baseline":
        from baseline import fakes
    else:
        from multi_agent import fakes

    bundle = BUNDLES / "dev_A_S1_clean"
    fakes.install(extraction_key=json.loads((bundle / "extraction_key.json").read_text(encoding="utf-8")))
    try:
        result, run_dir = runner.run_recorded(bundle, schemas.RunConfig(mode=mode), runs_root=tmp_path,
                                              run_id=f"score_{mode}", approve=True)
    finally:
        fakes.uninstall()
    assert result.status == "completed"
    score = score_run_dir(run_dir, bundle)
    assert json.loads((run_dir / "score.json").read_text(encoding="utf-8"))["pqs"] == score["pqs"]
    assert score["run_id"] == f"score_{mode}" and score["plan_version"] == result.plan_version
    if mode == "multi_agent":  # Intake saved every extraction in the trace
        assert len(extractions_from_run(run_dir)) == len(_extractions(bundle))
        assert score["metrics"]["q1_extraction_f1"] == pytest.approx(1.0)
    else:
        assert extractions_from_run(run_dir) is None and score["metrics"]["q1_extraction_f1"] is None
