"""multi_agent/prefill.py: the multi-agent Planner's tool arguments filled from Intake's extractions.

With the extraction key as Intake output and only the work orders decided (wo_id, item, qty,
due date, as in the answer key), the filled mrp_tool and schedule_tool inputs must reproduce the
key's materials, shortages and POs exactly, and give a schedule the v2 plan validator accepts.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation._core import ensure_project_on_path
from evaluation.plan_scoring import score_run

ensure_project_on_path()
from core.schemas import MrpToolInput, ScheduleToolInput  # noqa: E402
from multi_agent.planner import PlannerDraft, assemble_plan, record_tool_output  # noqa: E402
from multi_agent.prefill import (PrefillError, fill_mrp_args, fill_schedule_args, relaxed_tool_defs,  # noqa: E402
                                 stock_positions)
from multi_agent.tools import anthropic_tool_defs  # noqa: E402
from tools.mrp import mrp_tool  # noqa: E402
from tools.schedule import schedule_tool  # noqa: E402

BUNDLES = Path(__file__).resolve().parents[1] / "project" / "data" / "bundles"
ALL = sorted(p for p in BUNDLES.iterdir() if (p / "answer_key.json").is_file() and not p.name.startswith("scale"))


def _load(bundle: Path) -> tuple[list[dict], dict]:
    docs = json.loads((bundle / "extraction_key.json").read_text(encoding="utf-8"))["documents"]
    return docs, json.loads((bundle / "answer_key.json").read_text(encoding="utf-8"))


def _plan_from_prefill(bundle: Path):
    docs, key = _load(bundle)
    wos = key["work_orders"]
    margs, _ = fill_mrp_args({"planning_start": key["planning_start"],
                              "demands": [{"wo_id": w["wo_id"], "item_code": w["item_code"], "qty": w["qty"],
                                           "uom": w["uom"]} for w in wos]}, docs)
    outputs: dict = {}
    record_tool_output(outputs, "mrp_tool", mrp_tool(MrpToolInput.model_validate(margs)).model_dump(mode="json"))
    sched = {"planning_start": key["planning_start"],
             "jobs": [{"wo_id": w["wo_id"], "item_code": w["item_code"], "qty": w["qty"], "due_date": w["due_date"]}
                      for w in wos]}
    if key.get("ot_work_centres") is not None:
        sched["ot_work_centres"] = key["ot_work_centres"]
    sargs, filled = fill_schedule_args(sched, docs, outputs["mrp_tool"], margs["demands"])
    record_tool_output(outputs, "schedule_tool",
                       schedule_tool(ScheduleToolInput.model_validate(sargs)).model_dump(mode="json"))
    draft = PlannerDraft(planning_start=key["planning_start"], rationale="prefill test",
                         work_orders=[{k: w[k] for k in ("wo_id", "item_code", "qty", "uom", "customer_po", "variant",
                                                         "bom_version", "priority", "due_date")} for w in wos],
                         flags=[{k: v for k, v in f.items() if k != "required"} for f in key["flags"]])
    return assemble_plan(draft, outputs, bundle_id=bundle.name, system_id="M-H"), filled


@pytest.mark.parametrize("bundle", ALL, ids=[b.name for b in ALL])
def test_filled_tool_inputs_reproduce_the_answer_key(bundle):
    plan, filled = _plan_from_prefill(bundle)
    score = score_run(plan, bundle)
    m = score["metrics"]
    assert (m["q2_material_reqs"], m["q3_shortage_f1"], m["q4_suggested_pos"]) == (1.0, 1.0, 1.0)
    assert score["plan_problems"] == [] and score["schedule_violations"] == []
    assert any(x.startswith("calendar: Mon-Sat, holidays 2026-12-23, 2026-12-25") for x in filled)


def _stock_doc(lines: list[dict]) -> list[dict]:
    return [{"document": "stock.xlsx", "doc_type": "stock_report", "fields": {"as_of": "2026-12-12"}, "lines": lines}]


def test_only_status_and_expiry_hold_stock_and_remarks_do_not():
    from datetime import date
    docs = _stock_doc([
        {"item_code": "A", "uom": "kg", "lot": "L1", "on_hand": 10, "reserved": 1, "status": "OK"},
        {"item_code": "A", "uom": "kg", "lot": "L2", "on_hand": 5, "status": "Quality hold"},
        {"item_code": "B", "uom": "kg", "batch": "B1", "qty": 7, "expiry": "2026-12-01"},
        {"item_code": "C", "uom": "pcs", "lot": "C1", "on_hand": 9, "status": None},  # remark only, e.g. "keep aside"
    ])
    docs.append({"document": "dn.pdf", "doc_type": "delivery_note",
                 "fields": {"document_no": "DN1", "item_code": "C", "lot": "C1", "qty": 8, "uom": "pcs"}})
    pos, notes = stock_positions(docs, date(2026, 12, 14))
    by = {p["item_code"]: p for p in pos}
    assert by["A"] == {"item_code": "A", "uom": "kg", "on_hand_qty": 15, "reserved_qty": 1, "on_hold_qty": 5}
    assert by["B"]["on_hold_qty"] == 7                      # expired before the planning start
    assert by["C"]["on_hand_qty"] == 8 and by["C"]["on_hold_qty"] == 0   # delivered qty, no hold
    assert any("delivery note quantity 8" in n for n in notes)


def test_supplier_email_eta_wins_and_missing_po_number_is_kept():
    docs = [{"document": "po.pdf", "doc_type": "supplier_purchase_order",
             "fields": {"po_number": "", "item_code": "X", "qty": 100, "uom": "pcs",
                        "expected_arrival_printed": "2026-12-15"}},
            {"document": "po2.pdf", "doc_type": "supplier_purchase_order",
             "fields": {"po_number": "P9", "item_code": "Y", "qty": 50, "uom": "pcs",
                        "expected_arrival_printed": "2026-12-15"}},
            {"document": "mail.eml", "doc_type": "supplier_email", "fields": {"po_number": "P9", "new_eta": "2026-12-22"}}]
    args, _ = fill_mrp_args({"planning_start": "2026-12-14", "demands": [
        {"wo_id": "WO-001", "item_code": "Z", "qty": 1, "uom": "pcs"}], "bom": [], "stock": []}, docs)
    supply = {s["item_code"]: s for s in args["open_supply"]}
    assert supply["Y"]["eta"] == "2026-12-22"
    assert supply["X"]["po_number"].startswith("(no number")


def test_given_arguments_are_used_as_given():
    docs, key = _load(ALL[0])
    args, filled = fill_mrp_args({"planning_start": key["planning_start"], "open_supply": [],
                                  "demands": [{"wo_id": "WO-009", "item_code": "TEE-CRW-BLK", "qty": 5, "uom": "pcs"}]},
                                 docs)
    assert args["open_supply"] == [] and [d["wo_id"] for d in args["demands"]] == ["WO-009"]
    assert not any(x.startswith("demands") or x.startswith("open_supply") for x in filled)


def test_a_job_without_routing_or_due_date_goes_back_to_the_planner():
    docs, key = _load(ALL[0])
    with pytest.raises(PrefillError, match="no routing found"):
        fill_schedule_args({"jobs": [{"wo_id": "WO-001", "item_code": "NOPE", "qty": 1, "due_date": "2027-01-01"}]},
                           docs)
    with pytest.raises(PrefillError, match="no due_date"):
        fill_schedule_args({"jobs": [{"wo_id": "WO-077", "item_code": key["work_orders"][0]["item_code"], "qty": 1}]},
                           docs)


def test_missing_delivery_date_is_not_invented():
    bundle = BUNDLES / "dev_B_S4_messy"   # its customer PO prints 'TBC'
    docs, key = _load(bundle)
    with pytest.raises(PrefillError, match="prints no delivery date"):
        fill_schedule_args({}, docs)


def test_relaxed_tool_definitions_make_every_argument_optional():
    defs = {d["name"]: d for d in relaxed_tool_defs(anthropic_tool_defs(["mrp_tool", "schedule_tool"]))}
    assert defs["mrp_tool"]["input_schema"]["required"] == []
    job = defs["schedule_tool"]["input_schema"]["$defs"]["ScheduleJob"]
    assert job["required"] == ["wo_id"] and "routing" in job["properties"]
    strict = {d["name"]: d for d in anthropic_tool_defs(["mrp_tool", "schedule_tool"])}
    assert strict["mrp_tool"]["input_schema"]["required"]   # the baseline's tools are unchanged
