"""Planner agent: turns the Intake extractions into a WorkOrderPlan using mrp_tool and schedule_tool.

The Planner decides (work orders, tool inputs, flags, rationale); the tools compute. To keep
output short and numbers exact, the Planner's final answer is a *draft* (work-order headers,
flags, assumptions, rationale) and `assemble_plan()` copies material requirements, shortages,
suggested POs and the schedule from the latest tool outputs into the WorkOrderPlan.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Optional

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.schemas import (FACTORY_TZ, Flag, MrpToolOutput, ScheduleToolOutput, Variant, WorkOrder,
                          WorkOrderPlan)

from .context import get_ctx
from core.harness import HarnessError, SchemaRepairFailed, run_tool_loop

from .llm import chat_model, parse_json_reply, spec_for
from .prefill import PrefillError, fill_mrp_args, fill_schedule_args, relaxed_tool_defs
from .prompts import load_prompt
from .tools import anthropic_tool_defs, dump, run_tool

PLANNER_TOOLS = ["mrp_tool", "schedule_tool"]
MAX_PLANNER_TURNS = 8
MAX_PLANNER_REPAIRS = 2   # a final answer can fail assembly (e.g. a WO missing from the schedule)


class PlannerError(HarnessError):
    pass


class PlanAssemblyError(ValueError):
    pass


class DraftWorkOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wo_id: str
    item_code: str
    qty: float = Field(gt=0)
    uom: str
    customer_po: str
    variant: Optional[Variant] = None
    bom_version: Optional[str] = None
    priority: int = Field(ge=1)
    due_date: date


class PlannerDraft(BaseModel):
    """The Planner's final answer. The rest of the plan comes from the tool outputs."""
    model_config = ConfigDict(extra="forbid")
    planning_start: date
    work_orders: list[DraftWorkOrder]
    flags: list[Flag] = []
    assumptions: list[str] = []
    rationale: str
    schedule_run: Optional[int] = Field(default=None, ge=1,
                                        description="The schedule_tool run # the plan uses; None = the latest")
    mrp_run: Optional[int] = Field(default=None, ge=1, description="The mrp_tool run # the plan uses; None = the latest")


def record_tool_output(tool_outputs: dict[str, Any], name: str, output: dict[str, Any]) -> int:
    """Keep every mrp_tool / schedule_tool output of the run, numbered from 1, so the final
    answer can name the run it uses (``schedule_run``). ``tool_outputs[name]`` stays the latest
    run until a plan is assembled, then it is the run the plan used. Returns the run number."""
    runs = tool_outputs.setdefault(f"{name}_runs", [])
    runs.append(output)
    tool_outputs[name] = output
    return len(runs)


def numbered_dump(run: int, output: BaseModel, filled: Optional[list[str]] = None) -> str:
    """A tool result as the model sees it: the output JSON with its run number first (and,
    for the multi-agent Planner, the arguments filled from the extractions)."""
    head: dict[str, Any] = {"run": run}
    if filled:
        head["filled"] = filled
    return json.dumps({**head, **json.loads(dump(output))}, separators=(",", ":"))


def _chosen(tool_outputs: dict[str, Any], name: str, run: Optional[int]) -> dict[str, Any]:
    if name not in tool_outputs:
        raise PlanAssemblyError(f"call {name} before giving the final plan")
    if run is None:
        return tool_outputs[name]
    runs = tool_outputs.get(f"{name}_runs") or [tool_outputs[name]]
    if run > len(runs):
        raise PlanAssemblyError(f"{name} run #{run} does not exist; runs 1 to {len(runs)} were made")
    return runs[run - 1]


def assemble_plan(draft: PlannerDraft, tool_outputs: dict[str, Any], *, bundle_id: str, system_id: str,
                  created_at: Optional[datetime] = None) -> WorkOrderPlan:
    """Draft + the chosen mrp_tool and schedule_tool runs (``draft.mrp_run`` / ``draft.schedule_run``,
    else the latest) -> validated WorkOrderPlan. On success ``tool_outputs[name]`` is set to the
    chosen run, so the Checker and rule_check see the same outputs as the plan."""
    mrp_out = _chosen(tool_outputs, "mrp_tool", draft.mrp_run)
    sched_out = _chosen(tool_outputs, "schedule_tool", draft.schedule_run)
    mrp = MrpToolOutput.model_validate(mrp_out)
    sched = ScheduleToolOutput.model_validate(sched_out)
    by_wo = {s.wo_id: s for s in sched.scheduled}
    missing = [w.wo_id for w in draft.work_orders if w.wo_id not in by_wo]
    if missing:
        which = f"schedule_tool run #{draft.schedule_run}" if draft.schedule_run else "the latest schedule_tool output"
        raise PlanAssemblyError(
            f"work orders {missing} are not in {which} "
            f"(scheduled: {sorted(by_wo)}). Call schedule_tool with every work order, using the same wo_id values.")
    work_orders = []
    for w in draft.work_orders:
        s = by_wo[w.wo_id]
        work_orders.append(WorkOrder(**w.model_dump(), planned_start=s.planned_start, planned_finish=s.planned_finish,
                                     is_late=s.is_late, days_late=s.days_late, operations=s.operations))
    try:
        plan = WorkOrderPlan(bundle_id=bundle_id, system_id=system_id,  # type: ignore[arg-type]
                             created_at=created_at or datetime.now(FACTORY_TZ),
                             planning_start=draft.planning_start, work_orders=work_orders,
                             material_requirements=mrp.material_requirements, shortages=mrp.shortages,
                             suggested_pos=mrp.suggested_pos, flags=draft.flags, assumptions=draft.assumptions,
                             rationale=draft.rationale)
    except ValidationError as exc:
        raise PlanAssemblyError(f"the assembled plan is invalid (check that mrp_tool demands use the "
                                f"same wo_id values as the work orders): {exc}") from exc
    tool_outputs["mrp_tool"], tool_outputs["schedule_tool"] = mrp_out, sched_out
    return plan


def _context_message(state: dict) -> str:
    """The Planner's user message: extractions plus any feedback from a previous round."""
    docs = sorted(state.get("extractions", []), key=lambda d: d["document"])
    parts = [f"Bundle: {state['bundle_id']}",
             "## Extracted documents (Intake output, one JSON object per file)",
             "\n".join(json.dumps(d, separators=(",", ":")) for d in docs)]
    if state.get("plan"):
        prev = {k: v for k, v in state["plan"].items() if k in ("planning_start", "work_orders", "shortages",
                                                                 "suggested_pos", "flags", "assumptions")}
        parts += [f"## Your previous plan (version {state.get('plan_version', 1)})", json.dumps(prev, separators=(",", ":"))]
    if state.get("checker_feedback"):
        parts += ["## Checker feedback: fix these issues in this revision",
                  "\n".join(f"- {i}" for i in state["checker_feedback"])]
    if state.get("human_notes"):
        parts += ["## The human planner rejected an earlier plan. Their notes are binding constraints:",
                  "\n".join(f"- {n}" for n in state["human_notes"])]
    if state.get("tool_outputs"):
        parts.append("Your last tool outputs are still valid if you do not change their inputs; call the tools "
                     "again for anything the feedback changes.")
    parts += ["## Tool arguments",
              TOOL_FILL_NOTE,
              "Plan now: call the tools, then give the final draft JSON."]
    return "\n\n".join(parts)


TOOL_FILL_NOTE = """In this system the tools already hold the Intake extractions above. Leave out any argument
you do not need to decide and it is filled from them by the rules in your instructions:
- mrp_tool: planning_start, demands (one per customer-PO line, WO-001... by due date, the PO's
  item and quantity), bom, stock (per item; hold / expired lots on hold), open_supply (a supplier
  email's new ETA wins), calendar (Mon-Sat and the capacity plan's holidays).
- schedule_tool: planning_start, jobs (the demands of your latest mrp_tool run, with the PO due
  dates, the routing's operations and mrp_tool's material_ready), work_centres, downtime (Open
  maintenance entries), wip, calendar. A job can name its routing with `routing` instead of
  operations.
Give an argument only to decide something: demands with mapped item codes or another quantity,
allow_overtime, ot_work_centres, a job moved to an alternate work centre. Each result's `filled`
says what was filled; read its warnings."""


def planner(state: dict) -> dict:
    ctx = get_ctx(state["run_id"])
    spec = spec_for("planner", ctx.config)
    llm, model_id = chat_model("planner", spec)
    version = int(state.get("plan_version", 0)) + 1
    reason = ("Re-planning after human rejection" if state.get("human_notes") and not state.get("checker_feedback")
              else "Revising after Checker feedback" if state.get("checker_feedback") else "Planning")
    ctx.emit("agent_start", agent="planner", model=model_id, summary=f"{reason} (plan v{version})")

    tools = relaxed_tool_defs(anthropic_tool_defs(PLANNER_TOOLS))
    tool_outputs: dict[str, Any] = dict(state.get("tool_outputs") or {})
    extractions = state.get("extractions") or []
    messages: list[BaseMessage] = [SystemMessage(load_prompt("planner")), HumanMessage(_context_message(state))]

    def finish(reply) -> WorkOrderPlan:  # ValueError / ValidationError -> sent back for repair
        draft = PlannerDraft.model_validate(parse_json_reply(reply))
        return assemble_plan(draft, tool_outputs, bundle_id=state["bundle_id"], system_id=ctx.config.system_id)

    try:
        plan: WorkOrderPlan = run_tool_loop(
            ctx, "planner", llm, model_id, messages, tools=tools,
            execute=lambda tc: _run_tool_call(ctx, tc, tool_outputs, extractions), finish=finish,
            max_turns=MAX_PLANNER_TURNS, max_repairs=MAX_PLANNER_REPAIRS, purpose=f"plan v{version}",
            repair_hint="Fix it (call the tools again if needed: schedule_tool with `jobs` left out schedules the "
                        "work orders of your latest mrp_tool run) and reply with the corrected draft JSON.").value
    except HarnessError as exc:
        if isinstance(exc, SchemaRepairFailed):
            raise
        raise PlannerError(str(exc)) from exc

    summary = (f"plan v{version}: {len(plan.work_orders)} WO, {len(plan.shortages)} shortage(s), "
               f"{len(plan.flags)} flag(s), {sum(w.is_late for w in plan.work_orders)} late")
    ctx.emit("agent_end", agent="planner", model=model_id, summary=summary, payload={"plan_version": version})
    ctx.handoff("planner", "checker", f"Planner → Checker: {summary}", {"plan_version": version})
    return {"plan": plan.model_dump(mode="json"), "plan_version": version, "tool_outputs": tool_outputs}


def _fill(name: str, args: dict, extractions: list[dict], tool_outputs: dict[str, Any]) -> tuple[dict, list[str]]:
    if name == "mrp_tool":
        args, filled = fill_mrp_args(args, extractions)
        tool_outputs["_mrp_demands"] = args["demands"]
        return args, filled
    return fill_schedule_args(args, extractions, tool_outputs.get("mrp_tool"), tool_outputs.get("_mrp_demands"))


def _run_tool_call(ctx, tc: dict, tool_outputs: dict[str, Any], extractions: Optional[list[dict]] = None) -> ToolMessage:
    name = tc.get("name")
    if name not in PLANNER_TOOLS:
        return ToolMessage(f"Unknown tool {name!r}. Available: {PLANNER_TOOLS}", tool_call_id=tc["id"], status="error")
    filled: list[str] = []
    try:
        args = tc.get("args") or {}
        if extractions is not None:
            args, filled = _fill(name, args, extractions, tool_outputs)
        out = run_tool(ctx, "planner", name, args)
    except PrefillError as exc:
        return ToolMessage(f"Invalid arguments for {name}: {exc}", tool_call_id=tc["id"], status="error")
    except ValidationError as exc:
        return ToolMessage(f"Invalid arguments for {name}: {str(exc)[:2000]}", tool_call_id=tc["id"], status="error")
    except Exception as exc:  # noqa: BLE001 - a tool bug goes back to the model, not up the stack
        ctx.emit("error", agent="planner", tool=name, summary=f"{name} failed: {type(exc).__name__}: {exc}")
        return ToolMessage(f"{name} failed: {type(exc).__name__}: {exc}", tool_call_id=tc["id"], status="error")
    n = record_tool_output(tool_outputs, name, out.model_dump(mode="json"))
    return ToolMessage(numbered_dump(n, out, filled), tool_call_id=tc["id"])
