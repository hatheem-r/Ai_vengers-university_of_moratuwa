"""Score one run's plan against its bundle's answer key (API.md 4.10, PQS Q1-Q9).

This is the adapter between the real formats and the pure metric functions:

    plan (WorkOrderPlan JSON)  +  bundle/answer_key.json, extraction_key.json, state.json
        -> Q1-Q9, PQS, pass/fail, schedule violations, missed and false flags

``score_run(plan, bundle_dir, extractions=...)`` scores a plan. ``score_run_dir(run_dir,
bundle_dir)`` scores a recorded run folder (latest plan, Intake extractions from the trace,
run status and budget from meta.json) and is what the API and the benchmark call.

Scoring choices (also in the report's limitations):

- **Two PQS values.** ``pqs`` leaves Q1 out (total weight 80) and is the score every system
  is compared and passed on, because the single-agent baseline produces no separate
  extraction. ``pqs_with_q1`` uses all of Q1-Q7 (weight 95) and exists only when the run
  saved Intake extractions (multi-agent). ``metrics.q1_extraction_f1`` is None otherwise.
- **Work orders are matched by content**, not by ID: customer PO + item code (+ variant colour,
  then quantity); a customer PO with a single key work order matches on the PO alone. A plan
  that numbers its work orders differently is not penalised. The predicted IDs are renamed to
  the key's IDs before Q6 and the schedule check.
- **Item codes are read the way the documents print them.** Messy bundles print item names
  (or buyer codes) but never the factory's master-data code, so a predicted ``item_code`` that
  is a master code, a master item name or a buyer code / style printed in the bundle is mapped
  to the master code (case, spaces and punctuation ignored) before Q2-Q4 and matching. An
  invented code that is none of these still does not match.
- **Quantities** are compared after the answer key's rounding rule: whole units for
  countable UoMs (pcs, cone, set, box, roll), 0.01 otherwise.
- **Q5 feasibility** re-checks the plan's operations with ``feasibility.evaluate_schedule``:
  one resource per work centre, down work centres (state.json ``downtime``) and material
  readiness. Material is ready on the earlier of the key's date (``solver.solve``, which
  assumes a new PO arriving on the supplier's master-data lead time) and the date the
  documents allow (free stock, then open POs by ETA with the real delayed ETAs;
  ``solver.document_ready_dates``). Supplier lead times are master data no document shows,
  so a plan is not held to a date it cannot know, and the key's own schedule stays
  feasible (the shortage is still scored by Q3/Q4 and its flag by Q7). Shift hours and rest days are not checked,
  because a plan's operation is one interval that pauses overnight.
- **Better than the key is not penalised (Q6).** When the schedule has no hard violation, a
  work order that finishes earlier than the key's and on or before its due date counts as
  correct, and as not late, and the key's ``due_date_risk`` flag for that work order is no
  longer required. The answer key comes from a simple greedy solver, so a good plan can beat it.
- **Flags cannot be gamed by volume (Q7/Q8).** Q7 is the F1 of required-flag recall and
  precision, every false flag costs 2 PQS points with no cap, and more than 3 false flags
  fails the run. A flag's evidence matches only through a document the key cites. (With
  recall alone and a 10-point cap, a plan raising one flag of every type citing every
  document averaged 89.8 and passed all 28 bundles; now it averages about 73 and passes none.)
- **Working days** for Q6 are Monday to Saturday minus the generator's public holidays.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path
from typing import Any

from evaluation._core import ensure_project_on_path, schemas, tracing
from evaluation.feasibility import evaluate_schedule
from evaluation.metrics import (due_date_accuracy, field_level_f1, flag_scores, material_requirements_scores,
                                schedule_feasibility_score, shortage_scores, suggested_po_scores)
from evaluation.score import calculate_pqs, determine_pass

COUNTABLE_UOMS = {"pcs", "cone", "set", "box", "roll"}
UNIT_CONVERSIONS: dict[str, tuple[str, float]] = {
    "g": ("kg", 0.001), "kg": ("kg", 1.0),
    "mm": ("m", 0.001), "cm": ("m", 0.01), "m": ("m", 1.0),
}
REST_WEEKDAYS = (6,)  # Sunday; the generated factories work Monday to Saturday
Q1 = "q1_extraction_f1"
# Plan validator (scoring v2): an operation may run only in the factory's daily window (08:00
# shift start, 8 h + 1 h lunch + at most 2 h overtime = 19:00) and needs at least its standard
# time there, less a tolerance for lunch handling and rounding.
DAY_OPEN, DAY_CLOSE = time(8, 0), time(19, 0)
DURATION_TOLERANCE = 0.10
BAD_PO_PENALTY = 2          # points per suggested PO that covers no shortage (or over-orders)
OVER_ESCALATION_PENALTY = 1  # points per flag sent to a human that the key's plan resolves


# --- bundle data ---------------------------------------------------------------------------

def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _generator():
    ensure_project_on_path()
    from data.generator import common, solver
    from data.generator.masters import MASTERS
    return common, solver, MASTERS


@lru_cache(maxsize=64)
def _reference(bundle_dir: str) -> dict[str, Any]:
    """What the scorer needs from a bundle, read once per bundle."""
    bundle = Path(bundle_dir)
    key = _read_json(bundle / "answer_key.json")
    state = _read_json(bundle / "state.json")
    extraction_key_path = bundle / "extraction_key.json"
    extraction_key = _read_json(extraction_key_path) if extraction_key_path.is_file() else None
    common, solver, masters = _generator()
    master = masters[state["profile"]]
    # The earlier of the key's ready date (which assumes a new or expedited PO arriving on the
    # supplier's master-data lead time) and the date the documents alone allow: a plan is
    # held only to readiness it could know, and the key's own schedule stays feasible.
    key_ready = solver.solve(state, master)["ready"]
    doc_ready = solver.document_ready_dates(state, master)
    ready = {wo: min(day, doc_ready.get(wo, day)) for wo, day in key_ready.items()}
    return {
        "key": key,
        "state": state,
        "extraction_key": extraction_key,
        "material_ready": ready,  # key WO id -> ISO date
        "holidays": sorted(d.isoformat() for d in common.HOLIDAYS),
        "item_aliases": _item_aliases(master, extraction_key),
        "master": master,
    }


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).casefold())


def _item_aliases(master: Mapping[str, Any], extraction_key: Mapping[str, Any] | None) -> dict[str, str]:
    """Normalised code / item name / style / buyer code -> master item code. Ambiguous aliases
    (one style for two items, say) are dropped, never guessed."""
    candidates: dict[str, set[str]] = {}

    def add(alias: Any, code: str) -> None:
        if alias:
            candidates.setdefault(_norm(alias), set()).add(code)

    for code, item in (master.get("items") or {}).items():
        add(code, code)
        add(item.get("name"), code)
        add(item.get("style"), code)
    for doc in (extraction_key or {}).get("documents") or []:
        for line in doc.get("lines") or (doc.get("fields") or {}).get("lines") or []:
            if isinstance(line, Mapping) and line.get("item_code"):
                add(line.get("buyer_ref"), line["item_code"])
    aliases = {alias: next(iter(codes)) for alias, codes in candidates.items() if len(codes) == 1}
    for code in (master.get("items") or {}):  # a master code always means itself
        aliases[_norm(code)] = code
    return aliases


def _canonical_items(records: Sequence[Mapping[str, Any]], aliases: Mapping[str, str]) -> list[dict[str, Any]]:
    out = []
    for record in records:
        record = dict(record)
        code = record.get("item_code")
        if code is not None:
            record["item_code"] = aliases.get(_norm(code), code)
        out.append(record)
    return out


# --- normalisation -------------------------------------------------------------------------

def _round_qty(value: Any, uom: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return value
    if uom in COUNTABLE_UOMS:
        return float(math.ceil(round(value, 6)))
    return round(float(value), 2)


def _rounded(records: Sequence[Mapping[str, Any]], *fields: str) -> list[dict[str, Any]]:
    out = []
    for record in records:
        record = dict(record)
        for field in fields:
            if field in record:
                record[field] = _round_qty(record[field], record.get("uom"))
        out.append(record)
    return out


def _colour(work_order: Mapping[str, Any]) -> Any:
    variant = work_order.get("variant") or {}
    return variant.get("colour") if isinstance(variant, Mapping) else None


def match_work_orders(predicted: Sequence[Mapping[str, Any]],
                      expected: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Predicted wo_id -> key wo_id, matched on customer PO and item code, then variant
    colour, then the closest quantity; a customer PO with exactly one key work order matches
    on the PO alone. Each key work order is used at most once."""
    unused = list(expected)
    mapping: dict[str, str] = {}
    for wo in predicted:
        candidates = [k for k in unused
                      if k.get("customer_po") == wo.get("customer_po") and k.get("item_code") == wo.get("item_code")]
        if not candidates:  # one key work order for this customer PO: the PO alone identifies it
            same_po = [k for k in expected if k.get("customer_po") == wo.get("customer_po")]
            candidates = [k for k in same_po if k in unused] if len(same_po) == 1 else []
        if not candidates:
            continue
        same_colour = [k for k in candidates if _colour(k) == _colour(wo)]
        pool = same_colour or candidates
        best = min(pool, key=lambda k: abs(float(k.get("qty") or 0) - float(wo.get("qty") or 0)))
        mapping[wo["wo_id"]] = best["wo_id"]
        unused.remove(best)
    return mapping


def _comparable_extraction(document: Mapping[str, Any]) -> dict[str, Any] | None:
    from evaluation.model_eval.intake_adapter import comparable
    try:
        return comparable(document)
    except Exception:  # an extraction that no longer parses scores zero fields
        return None


def _extraction_map(documents: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for doc in documents:
        name = doc.get("document")
        value = _comparable_extraction(doc)
        if name and value is not None:
            out[str(name)] = value
    return out


# --- schedule ------------------------------------------------------------------------------

def _start_of_day(iso_day: str) -> str:
    return datetime.combine(date.fromisoformat(iso_day), time(0, 0), schemas.FACTORY_TZ).isoformat()


def _downtime_windows(state: Mapping[str, Any]) -> dict[str, list[dict[str, str]]]:
    windows: dict[str, list[dict[str, str]]] = {}
    for item in state.get("downtime") or []:
        start = date.fromisoformat(str(item["start"]))
        end = date.fromisoformat(str(item["end"]))  # inclusive
        windows.setdefault(item["wc"], []).append({
            "start": datetime.combine(start, time(0, 0), schemas.FACTORY_TZ).isoformat(),
            "end": datetime.combine(date.fromordinal(end.toordinal() + 1), time(0, 0), schemas.FACTORY_TZ).isoformat(),
        })
    return windows


def _operations(work_orders: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"work_order_id": wo["wo_id"], "machine_id": op["machine_id"], "start": op["start"],
             "end": op["end"], "operation_id": f"{wo['wo_id']}/{op.get('seq')}"}
            for wo in work_orders for op in wo.get("operations") or []]


def _describe_violation(v: Mapping[str, Any]) -> str:
    kind = v.get("type", "violation")
    if kind == "validation_error":
        return f"validation_error: {v.get('field')}: {v.get('message')}"
    wos = ", ".join(v.get("work_order_ids") or [])
    ts = v.get("timestamps") or {}
    when = f"{ts.get('start', '?')} to {ts.get('end', '?')}"
    extra = ""
    if kind == "material_unavailable":
        extra = f"; material ready {ts.get('material_ready_at')}"
    elif kind == "downtime_overlap":
        extra = f"; down {ts.get('downtime_start')} to {ts.get('downtime_end')}"
    return f"{kind} on {v.get('machine_id')}: {wos} {when}{extra}"


def _is_on_time(work_order: Mapping[str, Any]) -> bool:
    finish = str(work_order.get("planned_finish", ""))[:10]
    return bool(finish) and finish <= str(work_order.get("due_date", ""))[:10]


# --- plan validator (scoring v2) -------------------------------------------------------------

def _aware(value: Any) -> datetime:
    moment = datetime.fromisoformat(str(value))
    return moment if moment.tzinfo else moment.replace(tzinfo=schemas.FACTORY_TZ)


def _working_minutes(start: datetime, end: datetime, down_days: Sequence[tuple[date, date]]) -> float:
    """Minutes of [start, end] inside the factory's daily window on working days the work
    centre is not down."""
    common, _, _ = _generator()
    start, end = start.astimezone(schemas.FACTORY_TZ), end.astimezone(schemas.FACTORY_TZ)
    total, day = 0.0, start.date()
    while day <= end.date():
        if common.is_working_day(day) and not any(a <= day <= b for a, b in down_days):
            lo = max(start, datetime.combine(day, DAY_OPEN, schemas.FACTORY_TZ))
            hi = min(end, datetime.combine(day, DAY_CLOSE, schemas.FACTORY_TZ))
            if hi > lo:
                total += (hi - lo).total_seconds() / 60
        day = date.fromordinal(day.toordinal() + 1)
    return total


def validate_plan(work_orders: Sequence[Mapping[str, Any]], ref: Mapping[str, Any]) -> list[str]:
    """Hard problems the feasibility check cannot see, from the hidden truth (state.json and
    master data), ITC-style. ``work_orders`` must already carry master item codes. Returns one
    sentence per problem; any problem fails the run (it counts as a hard schedule violation).

    1. Every customer PO is planned in full (sum of its work orders >= the PO quantity).
    2. Every routing step of the item is scheduled, for the work order's full quantity.
    3. Each operation gets at least its standard time (setup + qty x std / (units x eff) on the
       work centre it runs on), counting only working-window minutes, less 10%.
    4. The claimed planned_finish and is_late match the operations.
    Without these, a plan could claim any finish date, drop steps or quantity, and still pass."""
    _, solver, _ = _generator()
    state, master = ref["state"], ref["master"]
    from data.generator.masters import routing_for
    down: dict[str, list[tuple[date, date]]] = {}
    for item in state.get("downtime") or []:
        down.setdefault(item["wc"], []).append((date.fromisoformat(str(item["start"])),
                                                 date.fromisoformat(str(item["end"]))))
    problems: list[str] = []
    order_items: dict[str, str] = {}
    for order in state.get("orders") or []:
        ordered = sum(float(line["qty"]) for line in order["lines"])
        planned = sum(float(wo.get("qty") or 0) for wo in work_orders if wo.get("customer_po") == order["po_no"])
        if planned + 1e-6 < ordered * (1 - 1e-3):
            problems.append(f"customer PO {order['po_no']}: {planned:g} of {ordered:g} planned")
        if len(order["lines"]) == 1:
            order_items[order["po_no"]] = order["lines"][0]["item_code"]
    for wo in work_orders:
        try:
            problems += _validate_work_order(wo, master, order_items, down, routing_for, solver)
        except (TypeError, ValueError, KeyError) as exc:
            problems.append(f"{wo.get('wo_id')}: unreadable work order ({type(exc).__name__}: {exc})")
    return problems


def _validate_work_order(wo, master, order_items, down, routing_for, solver) -> list[str]:
    problems: list[str] = []
    wo_id, qty = wo.get("wo_id"), float(wo.get("qty") or 0)
    item = wo.get("item_code")
    if item not in (master.get("items") or {}):
        item = order_items.get(wo.get("customer_po"))
    try:
        routing = routing_for(master, item) if item else None
    except KeyError:
        routing = None
    if routing is None:
        return [f"{wo_id}: not an item or customer PO of this bundle"]
    ops = sorted(wo.get("operations") or [], key=lambda op: op.get("seq") or 0)
    if len(ops) < len(routing):
        problems.append(f"{wo_id}: {len(ops)} of {len(routing)} routing steps scheduled")
    for op, (_seq, _name, _wc, std, setup) in zip(ops, routing):
        wc = op.get("machine_id")
        if wc not in master["work_centres"]:
            problems.append(f"{wo_id} op {op.get('seq')}: unknown work centre {wc}")
            continue
        op_qty = float(op.get("qty") or qty)
        if op_qty + 1e-6 < qty * (1 - 1e-3):
            problems.append(f"{wo_id} op {op.get('seq')}: runs {op_qty:g} of {qty:g}")
        need = solver.duration(master, wc, op_qty, std, setup)
        have = _working_minutes(_aware(op["start"]), _aware(op["end"]), down.get(wc, []))
        if have < need * (1 - DURATION_TOLERANCE):
            problems.append(f"{wo_id} op {op.get('seq')} on {wc}: {have:.0f} working min for {need:.0f} min of work")
    if ops:
        last = max(_aware(op["end"]) for op in ops)
        if wo.get("planned_finish") and abs((_aware(wo["planned_finish"]) - last).total_seconds()) > 60:
            problems.append(f"{wo_id}: claims finish {str(wo['planned_finish'])[:16]}, "
                            f"operations end {last.isoformat()[:16]}")
        late = last.astimezone(schemas.FACTORY_TZ).date() > date.fromisoformat(str(wo.get("due_date"))[:10])
        if bool(wo.get("is_late")) != late:
            problems.append(f"{wo_id}: is_late={bool(wo.get('is_late'))} but its operations end "
                            f"{'after' if late else 'by'} the due date")
    return problems


# --- scoring -------------------------------------------------------------------------------

def score_run(plan: Any, bundle_dir: Path | str, *, extractions: Sequence[Mapping[str, Any]] | None = None,
              run_success: bool = True, within_budget: bool = True) -> dict[str, Any]:
    """Score one plan (WorkOrderPlan or its JSON) against ``bundle_dir``'s answer key.

    ``extractions`` are the Intake documents of the run (None when the system has no Intake
    step, e.g. the baseline): Q1 and ``pqs_with_q1`` are then None."""
    bundle_dir = Path(bundle_dir)
    if not (bundle_dir / "answer_key.json").is_file():
        raise FileNotFoundError(f"{bundle_dir.name} has no answer_key.json")
    ref = _reference(str(bundle_dir.resolve()))
    key = ref["key"]

    schema_valid = True
    schema_error = None
    if isinstance(plan, schemas.WorkOrderPlan):
        plan_json = plan.model_dump(mode="json")
    else:
        plan_json = json.loads(json.dumps(plan, default=str))
        try:
            plan_json = schemas.WorkOrderPlan.model_validate(plan_json).model_dump(mode="json")
        except ValueError as exc:
            schema_valid = False
            schema_error = str(exc).splitlines()[0]

    # Item codes as the documents print them -> master codes (see the module docstring).
    aliases = ref["item_aliases"]
    for section in ("work_orders", "material_requirements", "shortages", "suggested_pos"):
        plan_json[section] = _canonical_items(plan_json.get(section) or [], aliases)

    # Work orders: rename predicted IDs to the key's, so Q6 and the schedule check line up.
    mapping = match_work_orders(plan_json.get("work_orders") or [], key["work_orders"])
    predicted_wos = []
    for wo in plan_json.get("work_orders") or []:
        wo = dict(wo)
        wo["wo_id"] = mapping.get(wo["wo_id"], f"unmatched:{wo['wo_id']}")
        predicted_wos.append(wo)

    material_ready = {wo_id: _start_of_day(day) for wo_id, day in ref["material_ready"].items()}
    raw_violations = evaluate_schedule(_operations(predicted_wos),
                                       downtime=_downtime_windows(ref["state"]),
                                       material_ready=material_ready)
    hard_violations = [v for v in raw_violations if v.get("type") != "validation_error"] or raw_violations
    plan_problems = validate_plan(plan_json.get("work_orders") or [], ref) if schema_valid else []

    # Q6 with "better than the key" credit, only for a schedule without hard violations.
    expected_wos = [dict(wo) for wo in key["work_orders"]]
    better_than_key = []
    if not raw_violations and not plan_problems:
        by_id = {wo["wo_id"]: wo for wo in predicted_wos}
        for exp in expected_wos:
            got = by_id.get(exp["wo_id"])
            if got and _is_on_time(got) and str(got["planned_finish"])[:10] < str(exp["planned_finish"])[:10]:
                exp["planned_finish"] = got["planned_finish"]
                exp["is_late"] = False
                better_than_key.append(exp["wo_id"])

    q2 = material_requirements_scores(_rounded(plan_json.get("material_requirements") or [], "required_qty"),
                                      _rounded(key["material_requirements"], "required_qty"),
                                      unit_conversions=UNIT_CONVERSIONS)
    q3 = shortage_scores(_rounded(plan_json.get("shortages") or [], "shortfall_qty"),
                         _rounded(key["shortages"], "shortfall_qty"), unit_conversions=UNIT_CONVERSIONS)
    q4 = suggested_po_scores(_rounded(plan_json.get("suggested_pos") or [], "qty"),
                             _rounded(key["shortages"], "shortfall_qty"), unit_conversions=UNIT_CONVERSIONS)
    q5 = schedule_feasibility_score([*hard_violations, *({"type": p} for p in plan_problems)])
    q6 = due_date_accuracy(predicted_wos, expected_wos, holidays=ref["holidays"], rest_weekdays=REST_WEEKDAYS)
    predicted_flags = plan_json.get("flags") or []
    expected_flags = [dict(flag) for flag in key["flags"]]
    for flag in expected_flags:  # a plan that beats the key's lateness owes no flag for it
        if flag.get("type") == "due_date_risk" and set(re.findall(r"\bWO-\d+\b", flag.get("message") or "")) & set(better_than_key):
            flag["required"] = False
    flags = flag_scores(predicted_flags, expected_flags)

    q1 = None
    if extractions is not None and ref["extraction_key"] is not None:
        q1 = field_level_f1(_extraction_map(extractions),
                            _extraction_map(ref["extraction_key"]["documents"]))["f1"]

    metrics: dict[str, Any] = {
        Q1: q1,
        "q2_material_reqs": q2["f1"],
        "q2_material_recall": q2["recall"],
        "q2_material_precision": q2["precision"],
        "q3_shortage_f1": q3["f1"],
        "q3_shortage_recall": q3["recall"],
        "q4_suggested_pos": q4["f1"],
        "q4_po_recall": q4["recall"],
        "q4_bad_pos": q4["bad_pos"],
        "q5_schedule_feasibility": q5,
        "q6_due_dates": q6["score"],
        "q7_flag_f1": flags["f1"],
        "q7_flag_recall": flags["recall"],
        "q7_flag_precision": flags["precision"],
        "q8_false_flags": flags["false_flags"],
        "q8_penalty": -2 * flags["false_flags"],
        "q9_gate_triggered": flags["q9_gate_triggered"],
        "over_escalations": flags["over_escalations"],
        "plan_problems": len(plan_problems),
    }
    if not schema_valid:  # nothing in an invalid plan can be trusted
        for name in ("q2_material_reqs", "q2_material_recall", "q2_material_precision", "q3_shortage_f1",
                     "q3_shortage_recall", "q4_suggested_pos", "q4_po_recall", "q5_schedule_feasibility",
                     "q6_due_dates", "q7_flag_f1", "q7_flag_recall", "q7_flag_precision"):
            metrics[name] = 0.0
    extra_penalty = BAD_PO_PENALTY * q4["bad_pos"] + OVER_ESCALATION_PENALTY * flags["over_escalations"]
    metrics["v2_penalty"] = -extra_penalty
    pqs = calculate_pqs(metrics, false_flags=flags["false_flags"], exclude=(Q1,), extra_penalty=extra_penalty)
    pqs_with_q1 = (calculate_pqs(metrics, false_flags=flags["false_flags"], extra_penalty=extra_penalty)
                   if q1 is not None else None)
    passed, fail_reasons = determine_pass(
        pqs, schema_valid=schema_valid, run_success=run_success, within_budget=within_budget,
        hard_schedule_violations=len(hard_violations) + len(plan_problems), missed_shortages=int(q3["missed"]),
        silently_accepted_compliance_breach=flags["silently_accepted_compliance_breaches"] > 0,
        false_flags=flags["false_flags"], silently_accepted_conflict=flags["silently_accepted_conflicts"] > 0)
    if schema_error:
        fail_reasons.append(f"Schema error: {schema_error}")

    return {
        "bundle_id": key.get("bundle_id", bundle_dir.name),
        "pqs": pqs,
        "pqs_with_q1": pqs_with_q1,
        "passed": passed,
        "fail_reasons": fail_reasons,
        "metrics": metrics,
        "schedule_violations": [_describe_violation(v) for v in hard_violations] + plan_problems,
        "plan_problems": plan_problems,
        "missed_flags": [{"type": expected_flags[i]["type"], "description": expected_flags[i].get("message", "")}
                         for i in flags["missed_indices"]],
        "false_flags": [{"flag_id": predicted_flags[i].get("flag_id"), "type": predicted_flags[i].get("type")}
                        for i in flags["false_flag_indices"]],
        "details": {
            "pqs_definition": ("scoring v2: Q2-Q7 (weight 80; Q2, Q4 and Q7 are F1), minus 2 per false flag, "
                               "2 per bad suggested PO and 1 per over-escalated flag; Q1 reported separately"),
            "scoring_version": 2,
            "work_order_mapping": mapping,
            "unmatched_work_orders": [wo["wo_id"] for wo in plan_json.get("work_orders") or []
                                      if wo["wo_id"] not in mapping],
            "better_than_key": better_than_key,
            "q3": q3,
            "q6": q6,
            "flags": {k: v for k, v in flags.items() if not k.endswith("_indices")},
            "schema_valid": schema_valid,
            "run_success": run_success,
            "within_budget": within_budget,
        },
    }


# --- run folders ---------------------------------------------------------------------------

def latest_plan(run_dir: Path | str) -> tuple[dict[str, Any] | None, int]:
    run_dir = Path(run_dir)
    versions = sorted((int(p.stem.split("_v")[1]), p) for p in run_dir.glob("plan_v*.json")
                      if p.stem.split("_v")[1].isdigit())
    if not versions:
        return None, 0
    version, path = versions[-1]
    return _read_json(path), version


def extractions_from_run(run_dir: Path | str) -> list[dict[str, Any]] | None:
    """The Intake extractions a run saved in its trace (multi-agent only), or None."""
    run_dir = Path(run_dir)
    if not (run_dir / "trace.jsonl").is_file():
        return None
    found: dict[str, dict[str, Any]] = {}
    for event in tracing.read_trace(run_dir):
        if event.type != "agent_end" or event.agent != "intake" or not event.item:
            continue
        payload = tracing.load_payload(run_dir, event) or {}
        if isinstance(payload.get("extraction"), Mapping):
            found[event.item] = payload["extraction"]  # last one wins after a re-plan
    return list(found.values()) or None


def checker_verdict_from_run(run_dir: Path | str) -> str | None:
    """The Checker's last verdict in a run's trace (multi-agent only), e.g. "fail_after_revision"
    for a plan the benchmark auto-approved although the Checker still had open issues."""
    run_dir = Path(run_dir)
    if not (run_dir / "trace.jsonl").is_file():
        return None
    verdict = None
    for event in tracing.read_trace(run_dir):
        if event.type == "checker_verdict":
            payload = tracing.load_payload(run_dir, event) or {}
            verdict = payload.get("verdict", verdict)
    return verdict


def score_run_dir(run_dir: Path | str, bundle_dir: Path | str, *, write: bool = True) -> dict[str, Any]:
    """Score a recorded run folder (runs/<run_id>/) and, by default, write score.json there."""
    run_dir = Path(run_dir)
    meta = _read_json(run_dir / "meta.json") if (run_dir / "meta.json").is_file() else {}
    plan, version = latest_plan(run_dir)
    if plan is None:
        raise ValueError(f"{run_dir.name} has no plan to score")
    error = meta.get("error") or {}
    status = meta.get("status")
    result = score_run(plan, bundle_dir, extractions=extractions_from_run(run_dir),
                       run_success=status in ("completed", "awaiting_approval"),
                       within_budget=error.get("code") != "budget_exceeded")
    result = {"run_id": meta.get("run_id", run_dir.name), "plan_version": version,
              "system_id": meta.get("system_id"), "checker_verdict": checker_verdict_from_run(run_dir), **result}
    if write:
        tmp = run_dir / "score.json.tmp"
        tmp.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        tmp.replace(run_dir / "score.json")
    return result
