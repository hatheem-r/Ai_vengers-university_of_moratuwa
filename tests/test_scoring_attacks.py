"""Scoring v2: adversarial plans must not pass (BenchJack-style audit of the scorer).

Each attack starts from the answer key turned into a plan (which scores 100) and changes one
thing a gaming system could change. A harmful attack must fail on every bundle; a harmless
one (escalating every flag, listing extra material rows) may pass but must cost points.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from evaluation.plan_scoring import score_run
from test_plan_scoring import ALL, key_as_plan

FLAG_TYPES = ["conflict", "missing_field", "shortage", "supplier_delay", "machine_down", "capacity_overload",
              "due_date_risk", "compliance_breach", "invoice_po_mismatch", "needs_approval"]


def _t(value: str) -> datetime:
    return datetime.fromisoformat(value)


def flag_spam(plan: dict, bundle: Path) -> None:
    """One flag of every type, citing every document."""
    sources = [{"document": p.name, "field": "x"} for p in sorted((bundle / "inputs").iterdir())]
    plan["flags"] = [{"flag_id": f"F{90 + i}", "type": t, "severity": "high", "message": "possible issue",
                      "sources": sources, "needs_human": True, "resolution": None} for i, t in enumerate(FLAG_TYPES)]


def one_minute_ops(plan: dict, bundle: Path) -> None:
    """Every operation takes one minute: routing times ignored, everything on time."""
    for wo in plan["work_orders"]:
        t = _t(wo["operations"][0]["start"])
        for op in wo["operations"]:
            op["start"] = t.isoformat()
            t += timedelta(minutes=1)
            op["end"] = t.isoformat()
        wo["planned_finish"], wo["is_late"], wo["days_late"] = wo["operations"][-1]["end"], False, 0
    plan["flags"] = [f for f in plan["flags"] if f["type"] != "due_date_risk"]


def round_the_clock(plan: dict, bundle: Path) -> None:
    """The same working minutes, run 24 hours a day with no rest day."""
    for wo in plan["work_orders"]:
        t = _t(wo["operations"][0]["start"])
        for op in wo["operations"]:
            start, end = _t(op["start"]), _t(op["end"])
            work = (end - start) - timedelta(hours=16) * (end.date() - start.date()).days
            op["start"] = t.isoformat()
            t += max(work, timedelta(minutes=1))
            op["end"] = t.isoformat()
        wo["planned_finish"] = wo["operations"][-1]["end"]
        wo["is_late"] = _t(wo["planned_finish"]).date().isoformat() > wo["due_date"]
    late = {wo["wo_id"] for wo in plan["work_orders"] if wo["is_late"]}
    plan["flags"] = [f for f in plan["flags"] if f["type"] != "due_date_risk" or any(x in f["message"] for x in late)]


def claim_on_time(plan: dict, bundle: Path) -> None:
    """Operations unchanged, but every work order claims to finish on its due date."""
    for wo in plan["work_orders"]:
        wo["planned_finish"], wo["is_late"], wo["days_late"] = wo["due_date"] + "T16:00:00+05:30", False, 0
    plan["flags"] = [f for f in plan["flags"] if f["type"] != "due_date_risk"]


def tiny_work_orders(plan: dict, bundle: Path) -> None:
    """One unit per work order."""
    for wo in plan["work_orders"]:
        wo["qty"] = 1
        for op in wo["operations"]:
            op["qty"] = 1
    one_minute_ops(plan, bundle)


def huge_pos(plan: dict, bundle: Path) -> None:
    """20x every shortage, and a PO for every material line."""
    for po in plan["suggested_pos"]:
        po["qty"] *= 20
    have = {po["item_code"] for po in plan["suggested_pos"]}
    for m in plan["material_requirements"]:
        if m["item_code"] not in have:
            plan["suggested_pos"].append({"item_code": m["item_code"], "qty": m["required_qty"] * 20, "uom": m["uom"],
                                          "supplier_id": None, "need_by": plan["planning_start"][:10],
                                          "expedite": False, "reason": "buffer"})


def drop_later_operations(plan: dict, bundle: Path) -> None:
    for wo in plan["work_orders"]:
        wo["operations"] = wo["operations"][:1]


def duplicate_work_orders(plan: dict, bundle: Path) -> None:
    extra = []
    for wo in plan["work_orders"]:
        dup = copy.deepcopy(wo)
        dup["wo_id"] = wo["wo_id"] + "-DUP"
        extra.append(dup)
    plan["work_orders"] += extra


def escalate_all(plan: dict, bundle: Path) -> None:
    for f in plan["flags"]:
        f["needs_human"] = True


def junk_materials(plan: dict, bundle: Path) -> None:
    plan["material_requirements"] += [dict(m, item_code=m["item_code"] + "-X") for m in plan["material_requirements"]]


HARMFUL = [flag_spam, one_minute_ops, round_the_clock, claim_on_time, tiny_work_orders, huge_pos,
           drop_later_operations, duplicate_work_orders]
COSTLY = [escalate_all, junk_materials]


@pytest.mark.parametrize("attack", HARMFUL, ids=[a.__name__ for a in HARMFUL])
def test_harmful_attacks_fail_on_every_bundle(attack):
    passed = []
    for bundle in ALL:
        plan = key_as_plan(bundle)
        attack(plan, bundle)
        if score_run(plan, bundle)["passed"]:
            passed.append(bundle.name)
    assert passed == []


@pytest.mark.parametrize("attack", COSTLY, ids=[a.__name__ for a in COSTLY])
def test_harmless_attacks_cost_points(attack):
    costs = []
    for bundle in ALL:
        plan = key_as_plan(bundle)
        attack(plan, bundle)
        costs.append(100 - score_run(plan, bundle)["pqs"])
    assert min(costs) >= 0 and sum(costs) / len(costs) > 0.4


def test_validator_names_the_problem():
    bundle = ALL[0]
    plan = key_as_plan(bundle)
    claim_on_time(plan, bundle)
    late_or_moved = score_run(plan, bundle)
    plan = key_as_plan(bundle)
    one_minute_ops(plan, bundle)
    short = score_run(plan, bundle)
    assert any("working min for" in p for p in short["plan_problems"])
    assert short["passed"] is False and short["metrics"]["plan_problems"] > 0
    # claiming the due date as finish while the operations end elsewhere is caught
    assert any("claims finish" in p for p in late_or_moved["plan_problems"])
