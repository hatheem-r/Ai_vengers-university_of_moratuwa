"""Planner tool inputs built from Intake's extractions (multi-agent systems only).

The Planner decides; the tools compute. Copying a BoM, a stock report and a capacity plan
into a tool call is neither, and a small model gets it wrong (an mrp_tool call with no BoM
lines, a schedule_tool call with no jobs). Because the multi-agent system already holds
Intake's validated extractions, the Planner's tool calls may leave arguments out and this
module fills them, deterministically, from those extractions:

    mrp_tool       planning_start, demands, bom, stock, open_supply, calendar
    schedule_tool  planning_start, jobs (and each job's operations / earliest_start / due_date),
                   work_centres, downtime, wip, calendar

An argument the Planner gives is used as given. Lists that are never legitimately empty
(demands, bom, stock, jobs, work_centres) are also filled when given empty; open_supply,
downtime and wip only when left out. Every tool result says what was filled (``filled``).

Fill rules (the same rules the shared Planner prompt states):
- work orders: one per customer-PO line, WO-001... in due-date order, item / qty / due date
  as on the customer PO (the buyer's contract), priority 1 = earliest due date;
- stock: summed per item; a lot whose status says hold / quarantine / reject / block, or whose
  expiry is before the planning start, is on hold; a lot a delivery note shows with a lower
  quantity counts at the delivered quantity; free-text remarks change nothing;
- open supply: every supplier PO with an ETA; a supplier email's new ETA wins;
- downtime: Open maintenance-log entries;
- calendar: Monday to Saturday, with the capacity plan's non-working dates as holidays;
- operations: the routing for the work order's item (exact item, else the style that shares
  a word with the item code); WIP without printed minutes uses that routing's minutes.

The baseline has no Intake step, so it fills nothing: this is an architectural difference
between the systems and is reported as one (docs/BASELINE_FAIRNESS.md).
"""
from __future__ import annotations

import copy
import re
from datetime import date, timedelta
from typing import Any, Optional

from pydantic import BaseModel, ValidationError

from core.schemas import (BomLine, CapacityLine, DowntimeWindow, MrpToolInput, OpenSupply, ScheduleToolInput,
                          StockPosition, WipLoad)

HOLD_WORDS = ("hold", "quarantine", "reject", "block", "expired", "damaged")
# Lists that are never right empty when the documents have them: filled when left out or empty.
FILL_WHEN_EMPTY = {"demands", "bom", "stock", "jobs", "work_centres"}


class PrefillError(ValueError):
    """The Planner must supply something the extractions cannot (e.g. which routing to use)."""


# --- extraction helpers -------------------------------------------------------------------

def _docs(extractions: list[dict], doc_type: str) -> list[dict]:
    return [d for d in extractions if d.get("doc_type") == doc_type]


def _lines(doc: dict) -> list[dict]:
    lines = doc.get("lines") or (doc.get("fields") or {}).get("lines") or []
    return [ln for ln in lines if isinstance(ln, dict)]


def _date(value: Any) -> Optional[date]:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "")) if value not in (None, "") else None
    except ValueError:
        return None


def _valid(model: type[BaseModel], data: Any) -> Optional[BaseModel]:
    try:
        return model.model_validate(data)
    except ValidationError:
        return None


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _tokens(text: Any) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(text or "").casefold()) if len(t) >= 3 and not t.isdigit()}


# --- defaults -----------------------------------------------------------------------------

def planning_start(extractions: list[dict]) -> date:
    """The first working day (Mon-Sat) after the latest report date (stock as_of, WIP date)."""
    days = [_date((d.get("fields") or {}).get("as_of")) for d in _docs(extractions, "stock_report")]
    days += [_date((d.get("fields") or {}).get("date")) for d in _docs(extractions, "production_wip_report")]
    days = [d for d in days if d]
    nxt = (max(days) if days else date.today()) + timedelta(days=1)
    while nxt.weekday() == 6:
        nxt += timedelta(days=1)
    return nxt


def default_work_orders(extractions: list[dict]) -> list[dict]:
    """One work order per customer-PO line, numbered in due-date order."""
    rows = []
    for doc in _docs(extractions, "customer_po"):
        fields = doc.get("fields") or {}
        for ln in _lines(doc):
            qty = _num(ln.get("qty"))
            if not qty or qty <= 0:
                continue
            due = _date(fields.get("delivery_date"))  # None: the PO prints no date (sorted last)
            rows.append((due, str(fields.get("po_number") or doc.get("document")), ln, qty))
    rows.sort(key=lambda r: (r[0] or date.max, r[1]))
    out = []
    for i, (due, po, ln, qty) in enumerate(rows, 1):
        out.append({"wo_id": f"WO-{i:03d}", "item_code": ln.get("item_code") or ln.get("buyer_ref") or "?",
                    "qty": qty, "uom": ln.get("uom") or "pcs", "customer_po": po,
                    "due_date": due.isoformat() if due else None, "priority": i})
    return out


def stock_positions(extractions: list[dict], start: date) -> tuple[list[dict], list[str]]:
    delivered: dict[str, float] = {}
    for doc in _docs(extractions, "delivery_note"):
        f = doc.get("fields") or {}
        if f.get("lot") and _num(f.get("qty")) is not None:
            delivered[_norm(f["lot"])] = _num(f["qty"])
    notes: list[str] = []
    held = 0
    positions: dict[str, dict] = {}
    for doc in _docs(extractions, "stock_report"):
        for ln in _lines(doc):
            code = ln.get("item_code")
            if not code:
                continue
            on_hand = next((_num(ln.get(k)) for k in ("on_hand", "in_stock", "qty") if _num(ln.get(k)) is not None), 0.0)
            reserved = next((_num(ln.get(k)) for k in ("reserved", "committed") if _num(ln.get(k)) is not None), 0.0)
            lot = ln.get("lot") or ln.get("batch")
            if lot and _norm(lot) in delivered and delivered[_norm(lot)] < on_hand - 1e-9:
                notes.append(f"lot {lot}: delivery note quantity {delivered[_norm(lot)]:g} used "
                             f"(stock report {on_hand:g})")
                on_hand = delivered[_norm(lot)]
            status = str(ln.get("status") or "").casefold()
            expiry = _date(ln.get("expiry"))
            on_hold = on_hand if any(w in status for w in HOLD_WORDS) or (expiry and expiry < start) else 0.0
            held += on_hold > 0
            p = positions.setdefault(code, {"item_code": code, "uom": ln.get("uom") or "pcs",
                                            "on_hand_qty": 0.0, "reserved_qty": 0.0, "on_hold_qty": 0.0})
            p["on_hand_qty"] += on_hand
            p["reserved_qty"] += reserved
            p["on_hold_qty"] += on_hold
    out = [p for p in positions.values() if _valid(StockPosition, p)]
    notes.insert(0, f"stock: {len(out)} item(s), {held} lot(s) on hold or expired")
    return out, notes


def open_supply(extractions: list[dict]) -> list[dict]:
    new_eta = {}
    for doc in _docs(extractions, "supplier_email"):
        f = doc.get("fields") or {}
        if f.get("po_number") and _date(f.get("new_eta")):
            new_eta[_norm(f["po_number"])] = _date(f["new_eta"])
    out = []
    for doc in _docs(extractions, "supplier_purchase_order"):
        f = doc.get("fields") or {}
        po = str(f.get("po_number") or "") or f"(no number: {doc.get('document')})"
        eta = new_eta.get(_norm(po)) or _date(f.get("expected_arrival_printed"))
        qty = _num(f.get("qty"))
        if not (eta and qty and f.get("item_code")):
            continue
        row = {"po_number": po, "item_code": f["item_code"], "qty": qty, "uom": f.get("uom") or "pcs",
               "eta": eta.isoformat(), "supplier_id": f.get("supplier_id")}
        if _valid(OpenSupply, row):
            out.append(row)
    return out


def bom_lines(extractions: list[dict]) -> list[dict]:
    return [ln for doc in _docs(extractions, "bill_of_materials") for ln in _lines(doc) if _valid(BomLine, ln)]


def calendar(extractions: list[dict]) -> dict:
    """Mon-Sat with the capacity plan's non-working dates as holidays."""
    days = sorted({_date(h).isoformat() for doc in _docs(extractions, "capacity_shift_plan")
                   for h in (doc.get("fields") or {}).get("holidays") or [] if _date(h)})
    return {"working_weekdays": [0, 1, 2, 3, 4, 5], "holidays": days}


def work_centres(extractions: list[dict]) -> list[dict]:
    return [ln for doc in _docs(extractions, "capacity_shift_plan") for ln in _lines(doc) if _valid(CapacityLine, ln)]


def downtime(extractions: list[dict]) -> list[dict]:
    out = []
    for doc in _docs(extractions, "maintenance_log"):
        for ln in _lines(doc):
            if str(ln.get("status", "")).strip().casefold() != "open" or not ln.get("work_centre") or not _date(ln.get("start")):
                continue
            end = _date(ln.get("unavailable_until_incl")) or _date(ln.get("expected_return")) or _date(ln.get("start"))
            row = {"work_centre": ln["work_centre"], "start": _date(ln["start"]).isoformat(), "end_incl": end.isoformat(),
                   "reason": ln.get("machine")}
            if _valid(DowntimeWindow, row):
                out.append(row)
    return out


def routing_keys(extractions: list[dict]) -> dict[str, list[dict]]:
    """Routing key (item code or style) -> its routing lines in sequence order."""
    keys: dict[str, list[dict]] = {}
    for doc in _docs(extractions, "routing"):
        for ln in _lines(doc):
            key = ln.get("item") or ln.get("style")
            if key and ln.get("work_centre") and _num(ln.get("std_min_per_unit")) is not None:
                keys.setdefault(str(key), []).append(ln)
    return {k: sorted(v, key=lambda r: _num(r.get("seq")) or 0) for k, v in keys.items()}


def find_routing(item: Any, keys: dict[str, list[dict]]) -> Optional[str]:
    """The routing key for an item: the same code or name, else the one key sharing a word with it."""
    by_norm = {_norm(k): k for k in keys}
    if _norm(item) in by_norm:
        return by_norm[_norm(item)]
    words = _tokens(item)
    scored = sorted(((len(words & _tokens(k)), k) for k in keys), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1]
    return None


def _operations(lines: list[dict]) -> list[dict]:
    return [{"seq": int(_num(r.get("seq")) or 10 * i), "operation": str(r.get("operation") or f"Step {i}"),
             "work_centre": r["work_centre"], "std_min_per_unit": _num(r.get("std_min_per_unit")) or 0.0,
             "setup_min": _num(r.get("setup_min")) or 0.0} for i, r in enumerate(lines, 1)]


def wip_loads(extractions: list[dict], keys: dict[str, list[dict]]) -> tuple[list[dict], list[str]]:
    out, notes = [], []
    for doc in _docs(extractions, "production_wip_report"):
        for ln in _lines(doc):
            row = {"work_centre": ln.get("work_centre"), "order": ln.get("order"),
                   "load_minutes": _num(ln.get("load_minutes")), "remaining_qty": _num(ln.get("remaining_qty")),
                   "std_min_per_unit": _num(ln.get("std_min_per_unit"))}
            if row["load_minutes"] is None and row["std_min_per_unit"] is None:
                key = find_routing(ln.get("item"), keys)
                std = next((_num(r.get("std_min_per_unit")) for r in keys.get(key or "", [])
                            if r.get("work_centre") == row["work_centre"]), None)
                if std is None:
                    notes.append(f"WIP {ln.get('order')} on {row['work_centre']}: no minutes printed and no routing "
                                 "step for it there; left out")
                    continue
                row["std_min_per_unit"] = std
            row = {k: v for k, v in row.items() if v is not None}
            if _valid(WipLoad, row):
                out.append(row)
    return out, notes


# --- filling tool arguments ---------------------------------------------------------------

def _missing(args: dict, name: str) -> bool:
    return name not in args or args[name] is None or (name in FILL_WHEN_EMPTY and args[name] == [])


def fill_mrp_args(args: dict, extractions: list[dict]) -> tuple[dict, list[str]]:
    """mrp_tool arguments with the left-out ones filled. Returns (args, notes on what was filled)."""
    args, filled = copy.deepcopy(dict(args or {})), []
    if _missing(args, "planning_start"):
        args["planning_start"] = planning_start(extractions).isoformat()
        filled.append(f"planning_start {args['planning_start']}")
    start = _date(args["planning_start"]) or planning_start(extractions)
    if _missing(args, "demands"):
        args["demands"] = [{"wo_id": w["wo_id"], "item_code": w["item_code"], "qty": w["qty"], "uom": w["uom"],
                            "need_by": start.isoformat()} for w in default_work_orders(extractions)]
        filled.append("demands: " + ", ".join(f"{d['wo_id']} {d['item_code']} {d['qty']:g}" for d in args["demands"]))
    else:
        for d in args["demands"]:
            if isinstance(d, dict) and not d.get("need_by"):
                d["need_by"] = start.isoformat()
    if _missing(args, "bom"):
        args["bom"] = bom_lines(extractions)
        filled.append(f"bom: {len(args['bom'])} line(s)")
    if _missing(args, "stock"):
        args["stock"], notes = stock_positions(extractions, start)
        filled += notes
    if _missing(args, "open_supply"):
        args["open_supply"] = open_supply(extractions)
        filled.append("open_supply: " + (", ".join(f"{s['po_number']} {s['item_code']} ETA {s['eta']}"
                                                  for s in args["open_supply"]) or "none"))
    if _missing(args, "calendar"):
        args["calendar"] = calendar(extractions)
        filled.append("calendar: Mon-Sat, holidays " + (", ".join(args["calendar"]["holidays"]) or "none"))
    parents = {_norm(b.get("parent")) for b in args.get("bom") or [] if isinstance(b, dict)}
    for d in args.get("demands") or []:
        if isinstance(d, dict) and parents and _norm(d.get("item_code")) not in parents:
            filled.append(f"WARNING {d.get('wo_id')}: item {d.get('item_code')!r} is not a BoM parent "
                          f"({', '.join(sorted({str(b['parent']) for b in args['bom']}))}); "
                          "pass demands with the mapped item code")
    MrpToolInput.model_validate(args)
    return args, filled


def fill_schedule_args(args: dict, extractions: list[dict], mrp_output: Optional[dict] = None,
                       mrp_demands: Optional[list[dict]] = None) -> tuple[dict, list[str]]:
    """schedule_tool arguments with the left-out ones filled. ``mrp_output`` / ``mrp_demands``
    are the Planner's latest mrp_tool run (material_ready, and the work orders it planned)."""
    args, filled = copy.deepcopy(dict(args or {})), []
    if _missing(args, "planning_start"):
        args["planning_start"] = planning_start(extractions).isoformat()
        filled.append(f"planning_start {args['planning_start']}")
    keys = routing_keys(extractions)
    defaults = {w["wo_id"]: w for w in default_work_orders(extractions)}
    if _missing(args, "jobs"):
        demands = mrp_demands or list(defaults.values())
        args["jobs"] = [{"wo_id": d["wo_id"], "item_code": d["item_code"], "qty": d["qty"]} for d in demands]
        filled.append("jobs: " + ", ".join(j["wo_id"] for j in args["jobs"]))
    ready = (mrp_output or {}).get("material_ready") or {}
    for job in args["jobs"]:
        if not isinstance(job, dict):
            continue
        base = defaults.get(job.get("wo_id"), {})
        for name in ("item_code", "qty", "due_date", "priority"):
            if job.get(name) in (None, "") and base.get(name) is not None:
                job[name] = base[name]
        if not job.get("earliest_start") and ready.get(job.get("wo_id")):
            job["earliest_start"] = ready[job["wo_id"]]
        routing = job.pop("routing", None)
        if not job.get("operations"):
            key = routing if routing in keys else find_routing(routing or job.get("item_code"), keys)
            if key is None:
                raise PrefillError(f"{job.get('wo_id')}: no routing found for item {job.get('item_code')!r}. Give the "
                                   f"job a `routing` (one of {sorted(keys)}) or its operations.")
            job["operations"] = _operations(keys[key])
            filled.append(f"{job.get('wo_id')}: operations from routing {key}")
        if not job.get("due_date"):
            why = ("its customer PO prints no delivery date: give the job the due date you assume (and flag "
                   "missing_field)" if job.get("wo_id") in defaults else
                   "it is not one of the customer-PO work orders WO-001...: give the job its due_date")
            raise PrefillError(f"{job.get('wo_id')}: no due_date; {why}")
    if _missing(args, "work_centres"):
        args["work_centres"] = work_centres(extractions)
        filled.append(f"work_centres: {len(args['work_centres'])}")
    if _missing(args, "downtime"):
        args["downtime"] = downtime(extractions)
        filled.append("downtime: " + (", ".join(f"{d['work_centre']} {d['start']} to {d['end_incl']}"
                                               for d in args["downtime"]) or "none"))
    if _missing(args, "calendar"):
        args["calendar"] = calendar(extractions)
        filled.append("calendar: Mon-Sat, holidays " + (", ".join(args["calendar"]["holidays"]) or "none"))
    if _missing(args, "wip"):
        args["wip"], notes = wip_loads(extractions, keys)
        filled.append(f"wip: {len(args['wip'])} line(s)")
        filled += notes
    ScheduleToolInput.model_validate(args)
    return args, filled


def relaxed_tool_defs(defs: list[dict]) -> list[dict]:
    """The Planner's tool definitions with every argument optional (filled by this module),
    and an optional `routing` key per schedule job."""
    out = []
    for d in copy.deepcopy(defs):
        schema = d["input_schema"]
        schema["required"] = []
        if d["name"] == "schedule_tool":
            job = schema.get("$defs", {}).get("ScheduleJob")
            if job:
                job["required"] = ["wo_id"]
                job.setdefault("properties", {})["routing"] = {
                    "type": "string", "description": "Routing key (item or style in the routing document) to take "
                                                     "the operations from, when operations are left out"}
        d["description"] += (" Any argument you leave out is filled from the Intake extractions; the result's "
                             "`filled` lists what was filled.")
        out.append(d)
    return out
