import { Fragment, useEffect, useState, type ReactNode } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Download,
  FileSpreadsheet,
  FileText,
  FileWarning,
  Loader2,
  Printer,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
} from "lucide-react";
import { useRunPlan, useRunStatus, useSubmitApproval } from "@/api/hooks";
import type { Flag, PlanResponse, RunStatusResponse, RunStep, SourceRef, WorkOrder } from "@/api/types";
import { useAppStore } from "@/state/appStore";
import { exportPlanAsExcelCsv, exportPlanAsJson, exportPlanAsPdf } from "@/lib/exportPlan";
import { cn, formatDateTime, formatShortDate } from "@/lib/utils";
import { MachineGantt } from "@/components/gantt/MachineGantt";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ErrorBanner } from "@/components/ui/ErrorBanner";
import { Skeleton } from "@/components/ui/Skeleton";

/**
 * One page for one plan: shows progress while the planner works, then the plan itself,
 * with approve / request changes at the bottom. Metrics, cost and trace live under Details.
 */
export function PlanPage() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const { activeRunId, setActiveRunId } = useAppStore();

  useEffect(() => {
    if (runId && runId !== activeRunId) setActiveRunId(runId);
  }, [runId, activeRunId, setActiveRunId]);

  const statusQuery = useRunStatus(runId);
  const run = statusQuery.data;
  const working = !run || run.status === "queued" || run.status === "running";
  const planReady =
    Boolean(run) && (run!.status === "awaiting_approval" || run!.status === "completed");

  const [selectedVersion, setSelectedVersion] = useState<number | undefined>(undefined);
  const planQuery = useRunPlan(runId, selectedVersion, planReady);

  if (statusQuery.error) {
    return (
      <div className="max-w-3xl mx-auto space-y-4">
        <ErrorBanner title="Could not load this plan" error={statusQuery.error} onRetry={() => statusQuery.refetch()} />
        <Button variant="outline" onClick={() => navigate("/")}>
          Start a new plan
        </Button>
      </div>
    );
  }

  if (!run) {
    return (
      <div className="max-w-3xl mx-auto space-y-4">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  }

  if (run.status === "failed") {
    return (
      <div className="max-w-3xl mx-auto space-y-4">
        <ErrorBanner
          title="Planning failed"
          error={run.error ? `${run.error.message} (${run.error.code})` : "The planner stopped without a plan."}
        />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={() => navigate("/")}>
            Try again
          </Button>
          <Link to={`/details/run/${run.run_id}/trace`}>
            <Button variant="outline">See what happened</Button>
          </Link>
        </div>
      </div>
    );
  }

  if (working) {
    return <PlanningProgress run={run} />;
  }

  if (planQuery.error) {
    return (
      <div className="max-w-3xl mx-auto">
        <ErrorBanner title="Could not load the plan" error={planQuery.error} onRetry={() => planQuery.refetch()} />
      </div>
    );
  }

  if (!planQuery.data) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  return (
    <PlanView
      run={run}
      planData={planQuery.data}
      selectedVersion={selectedVersion}
      onSelectVersion={setSelectedVersion}
    />
  );
}

/* ------------------------------------------------------------------ */
/* Progress while the planner runs                                     */
/* ------------------------------------------------------------------ */

const FRIENDLY_STEP: Record<string, string> = {
  intake: "Reading your documents",
  planner: "Building the plan",
  checker: "Checking the plan",
  approval: "Ready for your review",
  agent: "Reading documents and planning",
};

function StepIcon({ status }: { status: RunStep["status"] }) {
  if (status === "done") return <CheckCircle2 className="h-5 w-5 text-status-nominal" strokeWidth={1.75} />;
  if (status === "running") return <Loader2 className="h-5 w-5 text-status-focus animate-spin" strokeWidth={1.75} />;
  if (status === "failed") return <FileWarning className="h-5 w-5 text-status-critical" strokeWidth={1.75} />;
  return <Circle className="h-5 w-5 text-faint" strokeWidth={1.5} />;
}

function PlanningProgress({ run }: { run: RunStatusResponse }) {
  const replanning = run.plan_version > 0;
  return (
    <div className="max-w-2xl mx-auto space-y-5 pt-4">
      <div className="text-center space-y-1">
        <h1 className="text-xl font-semibold tracking-tight">
          {replanning ? "Revising the plan with your notes" : "Preparing your work order plan"}
        </h1>
        <p className="text-sm text-muted">
          This usually takes a minute or two. You can leave this page open; it updates by itself.
        </p>
      </div>

      <ol className="rounded-lg border border-hairline bg-surface divide-y divide-hairline">
        {run.steps.map((step) => (
          <li key={step.key} className="px-5 py-4 flex items-start gap-3">
            <StepIcon status={step.status} />
            <div className="flex-1 min-w-0 space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span
                  className={cn(
                    "text-sm font-medium",
                    step.status === "pending" ? "text-muted" : "text-ink"
                  )}
                >
                  {FRIENDLY_STEP[step.key] ?? step.label}
                </span>
                {step.progress && (
                  <span className="text-xs text-muted tabular-nums">
                    {step.progress.done} of {step.progress.total}
                  </span>
                )}
              </div>
              {step.progress && step.progress.total > 0 && (
                <div className="h-1.5 w-full rounded-full bg-subtle overflow-hidden">
                  <div
                    className="h-full bg-status-nominal transition-all duration-300"
                    style={{ width: `${Math.round((step.progress.done / step.progress.total) * 100)}%` }}
                  />
                </div>
              )}
              {step.status === "running" && step.detail && (
                <p className="text-xs text-muted">{step.detail}</p>
              )}
            </div>
          </li>
        ))}
      </ol>

      <div className="text-center">
        <Link
          to={`/details/run/${run.run_id}`}
          className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-ink"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.5} />
          Show technical details (agents, cost, latency)
        </Link>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* The plan                                                            */
/* ------------------------------------------------------------------ */

function CitationChip({ src }: { src: SourceRef }) {
  const loc = [src.page !== null ? `p.${src.page}` : null, src.row !== null ? `row ${src.row}` : null]
    .filter(Boolean)
    .join(", ");
  return (
    <span className="inline-flex items-center gap-1.5 rounded border border-hairline bg-subtle px-2 py-0.5 text-[11px] text-ink">
      <FileText className="h-3 w-3 text-status-focus shrink-0" strokeWidth={1.5} />
      <span>{src.document}</span>
      <span className="text-muted">· {src.field}</span>
      {src.value !== null && src.value !== undefined && (
        <span className="font-semibold text-status-focus">= {String(src.value)}</span>
      )}
      {loc && <span className="text-faint">({loc})</span>}
    </span>
  );
}

function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: string; tone?: string }) {
  return (
    <div className="rounded-lg border border-hairline bg-surface p-4">
      <div className="text-xs text-muted">{label}</div>
      <div className={cn("text-2xl font-semibold mt-1 tabular-nums", tone)}>{value}</div>
      {sub && <div className="text-[11px] text-faint mt-0.5">{sub}</div>}
    </div>
  );
}

function PlanView({
  run,
  planData,
  selectedVersion,
  onSelectVersion,
}: {
  run: RunStatusResponse;
  planData: PlanResponse;
  selectedVersion: number | undefined;
  onSelectVersion: (v: number | undefined) => void;
}) {
  const { plan, plan_version, approval } = planData;
  const approvalMutation = useSubmitApproval(run.run_id);
  const [notes, setNotes] = useState("");
  const [validationMsg, setValidationMsg] = useState<string | null>(null);
  const [expandedWoId, setExpandedWoId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("wos");

  const isAwaiting = run.status === "awaiting_approval";
  const lateCount = plan.work_orders.filter((w) => w.is_late).length;
  const attentionFlags = plan.flags.filter((f) => f.needs_human || f.severity === "high");
  const versionOptions = Array.from({ length: run.plan_version }, (_, i) => i + 1);

  const handleDecision = async (decision: "approve" | "reject") => {
    setValidationMsg(null);
    if (decision === "reject" && !notes.trim()) {
      setValidationMsg("Tell the planner what to change, e.g. \"Do not use overtime on Sunday\".");
      return;
    }
    try {
      await approvalMutation.mutateAsync({ decision, notes: notes.trim() || undefined });
      setNotes("");
      onSelectVersion(undefined);
    } catch {
      // shown by the error banner
    }
  };

  const flagsForWo = (wo: WorkOrder): Flag[] =>
    plan.flags.filter(
      (f) =>
        f.message.includes(wo.wo_id) ||
        f.message.includes(wo.customer_po) ||
        plan.shortages.some((s) => s.affected_work_orders.includes(wo.wo_id) && f.message.includes(s.item_code))
    );

  return (
    <div className={cn("space-y-5", isAwaiting && "pb-28")}>
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-semibold tracking-tight">Work order plan</h1>
            {approval.status === "approved" ? (
              <Badge tone="nominal">
                <CheckCircle2 className="h-3 w-3" /> Approved
              </Badge>
            ) : (
              <Badge tone="warning">Waiting for your approval</Badge>
            )}
          </div>
          <p className="text-xs text-muted mt-1">
            {plan.bundle_id} · planning from {formatShortDate(plan.planning_start)}
            {run.plan_version > 1 && ` · version ${selectedVersion ?? run.plan_version} of ${run.plan_version}`}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 no-print">
          {versionOptions.length > 1 && (
            <select
              aria-label="Plan version"
              value={selectedVersion ?? run.plan_version}
              onChange={(e) => onSelectVersion(Number(e.target.value))}
              className="h-7 rounded border border-hairline bg-surface px-2 text-xs"
            >
              {versionOptions.map((v) => (
                <option key={v} value={v}>
                  Version {v}
                  {v === run.plan_version ? " (latest)" : ""}
                </option>
              ))}
            </select>
          )}
          <Button variant="outline" size="sm" onClick={() => exportPlanAsExcelCsv(plan, plan_version)}>
            <FileSpreadsheet className="h-3.5 w-3.5 text-status-nominal" strokeWidth={1.5} />
            Excel
          </Button>
          <Button variant="outline" size="sm" onClick={() => exportPlanAsPdf()}>
            <Printer className="h-3.5 w-3.5" strokeWidth={1.5} />
            PDF
          </Button>
          <Button variant="ghost" size="sm" onClick={() => exportPlanAsJson(plan, plan_version)}>
            <Download className="h-3.5 w-3.5" strokeWidth={1.5} />
            JSON
          </Button>
        </div>
      </div>

      {approvalMutation.error && <ErrorBanner title="Could not save your decision" error={approvalMutation.error} />}
      {approval.status === "approved" && approval.notes && (
        <div className="rounded-lg border border-status-nominal/30 bg-status-nominal/5 px-4 py-2.5 text-xs text-ink">
          Your approval note: “{approval.notes}”
        </div>
      )}

      {/* Summary */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Work orders" value={plan.work_orders.length} />
        <Stat
          label="Late against due date"
          value={lateCount}
          tone={lateCount > 0 ? "text-status-critical" : "text-status-nominal"}
          sub={lateCount > 0 ? "see Work orders" : "all on time"}
        />
        <Stat
          label="Material shortages"
          value={plan.shortages.length}
          tone={plan.shortages.length > 0 ? "text-status-warning" : "text-status-nominal"}
          sub={`${plan.suggested_pos.length} purchase order${plan.suggested_pos.length === 1 ? "" : "s"} suggested`}
        />
        <Stat
          label="Needs your attention"
          value={attentionFlags.length}
          tone={attentionFlags.length > 0 ? "text-status-critical" : "text-status-nominal"}
          sub={`${plan.flags.length} issue${plan.flags.length === 1 ? "" : "s"} in total`}
        />
      </div>

      {/* Why this plan */}
      <div className="rounded-lg border border-hairline bg-surface p-4 space-y-2">
        <div className="text-sm font-semibold">Why this plan</div>
        <p className="text-sm text-ink leading-relaxed">{plan.rationale}</p>
        {plan.assumptions.length > 0 && (
          <ul className="pt-2 border-t border-hairline/70 space-y-1 text-xs text-muted list-disc pl-4">
            {plan.assumptions.map((a, idx) => (
              <li key={idx}>{a}</li>
            ))}
          </ul>
        )}
        {plan.checker && plan.checker.open_issues.length > 0 && (
          <div className="pt-2 border-t border-hairline/70 space-y-1">
            {plan.checker.open_issues.map((open, i) => (
              <div key={i} className="text-xs text-status-warning font-medium flex gap-1.5">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-px" /> {open}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Plan detail */}
      <Tabs.Root value={activeTab} onValueChange={setActiveTab} className="space-y-3">
        <Tabs.List className="flex flex-wrap gap-1 border-b border-hairline no-print">
          {[
            { id: "wos", label: "Work orders", count: plan.work_orders.length },
            { id: "schedule", label: "Machine schedule", count: null },
            { id: "materials", label: "Materials", count: plan.shortages.length || null },
            { id: "issues", label: "Issues", count: plan.flags.length || null },
          ].map((t) => (
            <Tabs.Trigger
              key={t.id}
              value={t.id}
              className="px-3.5 py-2 text-sm font-medium text-muted data-[state=active]:text-status-focus data-[state=active]:border-b-2 data-[state=active]:border-status-focus transition-colors flex items-center gap-1.5 -mb-px"
            >
              {t.label}
              {t.count !== null && (
                <span className="text-[10px] rounded-full bg-subtle border border-hairline px-1.5">{t.count}</span>
              )}
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        <Tabs.Content value="wos" className="focus:outline-none">
          <div className="rounded-lg border border-hairline bg-surface overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-hairline bg-subtle/60 text-[11px] font-semibold text-muted">
                  <th className="py-2.5 px-3 w-8" />
                  <th className="py-2.5 px-3">Work order</th>
                  <th className="py-2.5 px-3">Customer PO</th>
                  <th className="py-2.5 px-3">Item</th>
                  <th className="py-2.5 px-3 text-right">Quantity</th>
                  <th className="py-2.5 px-3">Start</th>
                  <th className="py-2.5 px-3">Finish / due</th>
                  <th className="py-2.5 px-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {plan.work_orders.map((wo) => {
                  const isOpen = expandedWoId === wo.wo_id;
                  const related = flagsForWo(wo);
                  return (
                    <Fragment key={wo.wo_id}>
                      <tr
                        onClick={() => setExpandedWoId(isOpen ? null : wo.wo_id)}
                        className="hover:bg-subtle/40 cursor-pointer transition-colors"
                      >
                        <td className="py-2.5 px-3 text-muted">
                          {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                        </td>
                        <td className="py-2.5 px-3 font-mono font-semibold">{wo.wo_id}</td>
                        <td className="py-2.5 px-3 font-mono">{wo.customer_po}</td>
                        <td className="py-2.5 px-3">
                          <span className="font-mono">{wo.item_code}</span>
                          {wo.variant && (
                            <span className="text-muted ml-1.5">
                              ({[wo.variant.colour, wo.variant.size].filter(Boolean).join(" / ")})
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums">
                          {wo.qty.toLocaleString()} {wo.uom}
                        </td>
                        <td className="py-2.5 px-3 text-muted">{formatDateTime(wo.planned_start)}</td>
                        <td className="py-2.5 px-3">
                          <span className={wo.is_late ? "text-status-critical font-semibold" : "text-ink"}>
                            {formatShortDate(wo.planned_finish)}
                          </span>
                          <span className="text-muted"> / {formatShortDate(wo.due_date)}</span>
                        </td>
                        <td className="py-2.5 px-3">
                          {wo.is_late ? (
                            <Badge tone="critical">{wo.days_late} day{wo.days_late === 1 ? "" : "s"} late</Badge>
                          ) : (
                            <Badge tone="nominal">On time</Badge>
                          )}
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="bg-subtle/30">
                          <td colSpan={8} className="p-4">
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                              <div className="space-y-1.5">
                                <div className="text-[11px] font-semibold text-muted">
                                  Operations ({wo.operations.length})
                                </div>
                                {wo.operations.map((op) => (
                                  <div
                                    key={op.seq}
                                    className="flex items-center justify-between rounded border border-hairline bg-surface px-2.5 py-1.5 text-[11px]"
                                  >
                                    <span>
                                      {op.seq}. {op.operation} on <strong>{op.machine_id}</strong>
                                    </span>
                                    <span className="text-muted">
                                      {formatShortDate(op.start)} to {formatShortDate(op.end)}
                                      {op.uses_overtime ? " (overtime)" : ""}
                                    </span>
                                  </div>
                                ))}
                              </div>
                              {related.length > 0 && (
                                <div className="space-y-1.5">
                                  <div className="text-[11px] font-semibold text-muted">Related issues</div>
                                  {related.map((f) => (
                                    <p key={f.flag_id} className="text-xs text-ink">
                                      {f.message}
                                    </p>
                                  ))}
                                  <div className="flex flex-wrap gap-1.5 pt-1">
                                    {related.flatMap((f) => f.sources).map((src, i) => (
                                      <CitationChip key={i} src={src} />
                                    ))}
                                  </div>
                                </div>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Tabs.Content>

        <Tabs.Content value="schedule" className="focus:outline-none">
          <div className="rounded-lg border border-hairline bg-surface p-4">
            <MachineGantt plan={plan} />
          </div>
        </Tabs.Content>

        <Tabs.Content value="materials" className="focus:outline-none space-y-4">
          {plan.suggested_pos.length > 0 && (
            <div className="rounded-lg border border-status-warning/40 bg-status-warning/[0.04] p-4 space-y-2.5">
              <div className="text-sm font-semibold">Suggested purchase orders</div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {plan.suggested_pos.map((po, i) => (
                  <div key={i} className="rounded border border-hairline bg-surface p-3 space-y-1 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold">
                        {po.item_code} · {po.qty.toLocaleString()} {po.uom}
                      </span>
                      {po.expedite && <Badge tone="warning">Expedite</Badge>}
                    </div>
                    <div className="text-muted">
                      Needed by <strong className="text-ink">{formatShortDate(po.need_by)}</strong>
                      {po.supplier_id && <> from {po.supplier_id}</>}
                    </div>
                    <p className="text-muted">{po.reason}</p>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="rounded-lg border border-hairline bg-surface overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-hairline bg-subtle/60 text-[11px] font-semibold text-muted">
                  <th className="py-2.5 px-3">Material</th>
                  <th className="py-2.5 px-3 text-right">Needed</th>
                  <th className="py-2.5 px-3 text-right">In stock</th>
                  <th className="py-2.5 px-3 text-right">Reserved</th>
                  <th className="py-2.5 px-3 text-right">On order</th>
                  <th className="py-2.5 px-3 text-right">Short by</th>
                  <th className="py-2.5 px-3">For work orders</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline tabular-nums">
                {plan.material_requirements.map((m) => (
                  <tr key={m.item_code} className="hover:bg-subtle/40">
                    <td className="py-2.5 px-3 font-mono font-semibold">{m.item_code}</td>
                    <td className="py-2.5 px-3 text-right">
                      {m.required_qty.toLocaleString()} {m.uom}
                    </td>
                    <td className="py-2.5 px-3 text-right">{m.on_hand_qty.toLocaleString()}</td>
                    <td className="py-2.5 px-3 text-right text-muted">{m.reserved_qty.toLocaleString()}</td>
                    <td className="py-2.5 px-3 text-right">{m.on_order_qty.toLocaleString()}</td>
                    <td className="py-2.5 px-3 text-right">
                      {m.net_shortage_qty > 0 ? (
                        <Badge tone="critical">
                          {m.net_shortage_qty.toLocaleString()} {m.uom}
                        </Badge>
                      ) : (
                        <span className="text-status-nominal">None</span>
                      )}
                    </td>
                    <td className="py-2.5 px-3 font-mono">{m.for_work_orders.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Tabs.Content>

        <Tabs.Content value="issues" className="focus:outline-none space-y-3">
          {plan.flags.length === 0 ? (
            <div className="rounded-lg border border-hairline bg-surface p-8 text-center text-sm text-muted">
              No conflicts, missing information or policy problems found.
            </div>
          ) : (
            plan.flags.map((flag) => (
              <div
                key={flag.flag_id}
                className={cn(
                  "rounded-lg border bg-surface p-4 space-y-2",
                  flag.severity === "high"
                    ? "border-status-critical/45"
                    : flag.severity === "medium"
                      ? "border-status-warning/45"
                      : "border-hairline"
                )}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    tone={flag.severity === "high" ? "critical" : flag.severity === "medium" ? "warning" : "neutral"}
                    className="capitalize"
                  >
                    {flag.type.replace(/_/g, " ")}
                  </Badge>
                  {flag.needs_human && (
                    <Badge tone="warning">
                      <ShieldAlert className="h-3 w-3" /> Needs your decision
                    </Badge>
                  )}
                </div>
                <p className="text-sm text-ink leading-relaxed">{flag.message}</p>
                {flag.sources.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-muted mr-1">From:</span>
                    {flag.sources.map((src, i) => (
                      <CitationChip key={i} src={src} />
                    ))}
                  </div>
                )}
                {flag.resolution && (
                  <div className="text-xs text-status-nominal pt-1 border-t border-hairline/60">
                    Resolution: {flag.resolution}
                  </div>
                )}
              </div>
            ))
          )}
        </Tabs.Content>
      </Tabs.Root>

      <div className="text-center no-print">
        <Link
          to={`/details/run/${run.run_id}`}
          className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-ink"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.5} />
          Technical details for this plan (agents, cost, latency, trace)
        </Link>
      </div>

      {/* Approve / request changes */}
      {isAwaiting && (
        <div className="fixed bottom-0 left-0 right-0 z-30 border-t border-hairline bg-surface/95 backdrop-blur px-4 sm:px-6 py-3 no-print">
          <div className="max-w-[1280px] mx-auto flex flex-col md:flex-row items-stretch md:items-center gap-3">
            <div className="flex-1 flex flex-col gap-1">
              <input
                type="text"
                value={notes}
                disabled={approvalMutation.isPending}
                onChange={(e) => {
                  setNotes(e.target.value);
                  if (validationMsg) setValidationMsg(null);
                }}
                placeholder="Notes (optional to approve; required to request changes, e.g. “No overtime on Line 2”)"
                className="w-full h-10 px-3 rounded border border-hairline bg-subtle/60 text-sm text-ink placeholder:text-faint focus:outline-none focus:border-status-focus disabled:opacity-70"
              />
              {validationMsg && (
                <span className="text-xs text-status-critical flex items-center gap-1">
                  <AlertTriangle className="h-3 w-3" /> {validationMsg}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <Button
                variant="danger"
                size="lg"
                disabled={approvalMutation.isPending}
                onClick={() => handleDecision("reject")}
              >
                <RotateCcw className="h-4 w-4" strokeWidth={1.5} />
                Request changes
              </Button>
              <Button
                variant="nominal"
                size="lg"
                disabled={approvalMutation.isPending}
                onClick={() => handleDecision("approve")}
              >
                <CheckCircle2 className="h-4 w-4" strokeWidth={1.75} />
                Approve plan
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
