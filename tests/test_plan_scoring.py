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
               "q5_schedule_feasibility": 1, "q6_due_dates": 1, "q7_flag_f1": 0.5}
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


# --- live-run fixes (2026-11-27 dev benchmark) -----------------------------------------------

DEV_A = BUNDLES / "dev_A_S1_clean"   # no flags expected
DEV_B = BUNDLES / "dev_B_S3_typical"  # castor shortage, no open PO: arrival date unknown to a planner

_NAMES = {"TEA-BOP-200": "Ceylon black tea BOP 200 g carton", "TEA-BOP-100": "Ceylon black tea BOP 100 g carton",
          "BOX-BOP-200": "Printed box BOP 200 g", "BOX-BOP-100": "Printed box BOP 100 g", "BLK-BOP": "Bulk black tea BOP grade",
          "CTN-24": "Shipper carton, 24 units", "CTN-48": "Shipper carton, 48 units",
          "FLM-INR-100": "Inner foil laminate, 100 g pouch", "FLM-INR-200": "Inner foil laminate, 200 g pouch"}


def _renamed_items(plan: dict, names: dict[str, str]) -> dict:
    for section in ("work_orders", "material_requirements", "shortages", "suggested_pos"):
        for record in plan[section]:
            record["item_code"] = names.get(record["item_code"], record["item_code"])
    return plan


def test_item_names_as_printed_score_like_master_codes():
    plan = _renamed_items(key_as_plan(DEV_C), _NAMES)
    score = score_run(plan, DEV_C)
    assert score["pqs"] == pytest.approx(100)
    assert score["details"]["work_order_mapping"] == {"WO-001": "WO-001", "WO-002": "WO-002"}


def test_buyer_codes_printed_on_the_po_count_as_the_item():
    plan = _renamed_items(key_as_plan(DEV_C), {"TEA-BOP-200": "SKU2059", "TEA-BOP-100": "sku 2058"})
    assert score_run(plan, DEV_C)["pqs"] == pytest.approx(100)


def test_an_invented_item_code_still_does_not_match():
    plan = _renamed_items(key_as_plan(DEV_C), {"BOX-BOP-200": "BOX-BOP-200G"})
    score = score_run(plan, DEV_C)
    assert score["metrics"]["q3_shortage_f1"] == 0 and score["metrics"]["q4_suggested_pos"] == 0


def test_one_key_work_order_per_customer_po_matches_on_the_po_alone():
    plan = _renamed_items(key_as_plan(DEV_C), {"TEA-BOP-200": "TEA-BOP-200G"})
    assert score_run(plan, DEV_C)["details"]["unmatched_work_orders"] == []


def test_extra_flag_on_a_bundle_with_no_flags_costs_only_q8():
    plan = key_as_plan(DEV_A)
    plan["flags"] = [{"flag_id": "F1", "type": "missing_field", "severity": "low", "message": "x",
                      "sources": [{"document": "stock_on_hand_odoo.xlsx", "field": "as_of"}], "needs_human": False}]
    score = score_run(plan, DEV_A)
    assert score["metrics"]["q7_flag_recall"] == 1.0
    assert score["metrics"]["q8_false_flags"] == 1 and score["pqs"] == pytest.approx(98)


def test_material_readiness_uses_only_dates_the_documents_show():
    # The key holds WO-001 until a new castor PO arrives (12-10, from a master-data lead time no
    # document shows). Starting on the planning date is not a violation for a planner.
    plan = key_as_plan(DEV_B)
    wo = plan["work_orders"][0]
    for op in wo["operations"]:
        op.update(start=_shift(op["start"], 3), end=_shift(op["end"], 3))
    wo.update(planned_start=wo["operations"][0]["start"], planned_finish=wo["operations"][-1]["end"])
    score = score_run(plan, DEV_B)
    # (shifting by calendar days can push an operation over a rest day, which the v2 plan
    # validator reports as too few working minutes; only material readiness is tested here)
    assert [v for v in score["schedule_violations"] if v not in score["plan_problems"]] == []
    assert not any("material" in v for v in score["schedule_violations"])


def test_late_flag_is_not_required_for_a_work_order_the_plan_finishes_on_time():
    plan = key_as_plan(DEV_C)
    wo = next(w for w in plan["work_orders"] if w["wo_id"] == "WO-002")
    for op in wo["operations"]:
        op.update(start=_shift(op["start"], 9), end=_shift(op["end"], 9))
    wo.update(planned_start=wo["operations"][0]["start"], planned_finish=wo["operations"][-1]["end"],
              is_late=False, days_late=0)
    plan["flags"] = [f for f in plan["flags"] if "WO-002" not in f["message"]]
    score = score_run(plan, DEV_C)
    assert score["missed_flags"] == [] and score["metrics"]["q7_flag_recall"] == 1.0


def test_one_unit_off_from_a_rounded_printed_bom_still_matches():
    plan = key_as_plan(DEV_C)
    for item in plan["material_requirements"]:
        if item["item_code"] == "CTN-24":
            item["required_qty"] += 1  # 1,201 from the printed 41.67 per 1,000 vs 1,200
    assert score_run(plan, DEV_C)["metrics"]["q2_material_reqs"] == 1.0


def test_customer_po_with_unmapped_item_code_counts_for_q1():
    docs = copy.deepcopy(_extractions(DEV_C))
    for doc in docs:
        if doc["doc_type"] == "customer_po":
            for line in doc["lines"]:
                del line["item_code"]  # Intake saves with exclude_none, so a null code disappears
    plan = key_as_plan(DEV_C)
    assert score_run(plan, DEV_C, extractions=docs)["metrics"]["q1_extraction_f1"] > 0.95


def test_best_before_flag_on_tea_bundles_is_optional():
    """Profile C POs ask for 18 months of best-before at shipment, while the raw tea lots in
    stock expire sooner. Agents raised this as a conflict or approval flag on 27 Nov; it is
    optional in the key, so raising it costs nothing and missing it costs nothing."""
    key = _key(DEV_C)
    shelf = [f for f in key["flags"] if "best-before" in f["message"]]
    assert shelf and all(f["required"] is False for f in shelf)
    base = key_as_plan(DEV_C)
    base["flags"] = [f for f in base["flags"] if "best-before" not in f["message"]]
    raised = dict(base, flags=base["flags"] + [{
        "flag_id": "FX", "type": "conflict", "severity": "medium", "needs_human": True, "resolution": None,
        "message": "Customer POs require 18 months best-before at shipment; bulk tea lots expire Jan-28.",
        "sources": [{"document": "customer_po_LSM-PO-3403.pdf", "field": "best-before requirement"},
                    {"document": "godown_summary_tally.xlsx", "field": "Expiry (Bulk black tea BOP grade)"}]}])
    for plan in (base, raised):
        score = score_run(plan, DEV_C)
        assert score["pqs"] == pytest.approx(100) and score["false_flags"] == []


FLAG_TYPES = ["conflict", "missing_field", "shortage", "supplier_delay", "machine_down", "capacity_overload",
              "due_date_risk", "compliance_breach", "invoice_po_mismatch", "needs_approval"]


@pytest.mark.parametrize("bundle", ALL, ids=[b.name for b in ALL])
def test_raising_every_flag_type_never_pays(bundle):
    """A plan that is right everywhere else but raises one flag of every type, citing every
    document, must not pass and must not beat the same plan with only the key's flags. (With
    recall-only Q7 and a 10-point cap it scored about 90 and passed every bundle.)"""
    base = key_as_plan(bundle)
    sources = [{"document": p.name, "field": "x"} for p in sorted((bundle / "inputs").iterdir())]
    spam = dict(base, flags=[{"flag_id": f"S{i}", "type": t, "severity": "high", "message": "possible issue",
                              "sources": sources, "needs_human": True, "resolution": None}
                             for i, t in enumerate(FLAG_TYPES)])
    score = score_run(spam, bundle)
    assert not score["passed"]
    assert any("false flags" in reason for reason in score["fail_reasons"])
    assert score["pqs"] < score_run(base, bundle)["pqs"]


def test_one_honest_extra_flag_costs_a_little_not_everything():
    plan = key_as_plan(DEV_C)
    plan["flags"].append({"flag_id": "F99", "type": "invoice_po_mismatch", "severity": "low", "message": "x",
                          "sources": [{"document": "not_in_bundle.pdf", "field": "total"}], "needs_human": False, "resolution": None})
    score = score_run(plan, DEV_C)
    assert score["passed"] and 85 <= score["pqs"] < 100
    assert score["metrics"]["q7_flag_recall"] == 1.0 and score["metrics"]["q7_flag_precision"] < 1.0
