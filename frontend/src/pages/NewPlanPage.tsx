import { useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  ChevronRight,
  FileSpreadsheet,
  FileText,
  FolderArchive,
  Image as ImageIcon,
  Loader2,
  UploadCloud,
  X,
} from "lucide-react";
import { useRunsList, useScenarios, useStartRun, useUploadBundle } from "@/api/hooks";
import type { ModelProfile, RunMode, RunStatusCode } from "@/api/types";
import { useAppStore } from "@/state/appStore";
import { cn, formatBytes, formatDateTime } from "@/lib/utils";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { ErrorBanner } from "@/components/ui/ErrorBanner";

type SystemChoice = "M-mix" | "M-S" | "B";

const SYSTEM_OPTIONS: Array<{
  id: SystemChoice;
  title: string;
  mode: RunMode;
  profile: ModelProfile;
  note: string;
}> = [
  {
    id: "M-mix",
    title: "Multi-agent, cost-optimised (recommended)",
    mode: "multi_agent",
    profile: "mix",
    note: "Haiku reads documents, Sonnet plans, Haiku checks.",
  },
  {
    id: "M-S",
    title: "Multi-agent, all Sonnet",
    mode: "multi_agent",
    profile: "sonnet",
    note: "Same pipeline with Sonnet in every role.",
  },
  {
    id: "B",
    title: "Single-agent baseline",
    mode: "baseline",
    profile: "sonnet",
    note: "One agent reads, plans and checks on its own.",
  },
];

function fileIcon(name: string) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  if (ext === "xlsx" || ext === "xls" || ext === "csv") {
    return <FileSpreadsheet className="h-4 w-4 text-status-nominal shrink-0" strokeWidth={1.5} />;
  }
  if (ext === "png" || ext === "jpg" || ext === "jpeg") {
    return <ImageIcon className="h-4 w-4 text-status-warning shrink-0" strokeWidth={1.5} />;
  }
  if (ext === "zip") {
    return <FolderArchive className="h-4 w-4 text-status-focus shrink-0" strokeWidth={1.5} />;
  }
  return <FileText className="h-4 w-4 text-status-focus shrink-0" strokeWidth={1.5} />;
}

export function statusLabel(status: RunStatusCode): { text: string; tone: "nominal" | "warning" | "critical" | "focus" } {
  switch (status) {
    case "completed":
      return { text: "Approved", tone: "nominal" };
    case "awaiting_approval":
      return { text: "Ready for review", tone: "warning" };
    case "failed":
      return { text: "Failed", tone: "critical" };
    default:
      return { text: "Planning…", tone: "focus" };
  }
}

export function NewPlanPage() {
  const navigate = useNavigate();
  const { setActiveRunId } = useAppStore();

  const [files, setFiles] = useState<File[]>([]);
  const [planName, setPlanName] = useState("");
  const [dragActive, setDragActive] = useState(false);
  const [sampleId, setSampleId] = useState("");
  const [systemChoice, setSystemChoice] = useState<SystemChoice>("M-mix");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const scenariosQuery = useScenarios("all");
  const runsQuery = useRunsList(undefined, 5);
  const uploadMutation = useUploadBundle();
  const startRunMutation = useStartRun();

  const busy = uploadMutation.isPending || startRunMutation.isPending;
  const system = SYSTEM_OPTIONS.find((o) => o.id === systemChoice)!;

  const addFiles = (incoming: FileList | null) => {
    if (!incoming || incoming.length === 0) return;
    // Copy now: the FileList is cleared when the input is reset below.
    const added = Array.from(incoming);
    setFiles((prev) => [...prev, ...added]);
    setSampleId("");
  };

  const startPlanning = async (bundleId: string) => {
    const started = await startRunMutation.mutateAsync({
      bundle_id: bundleId,
      mode: system.mode,
      model_profile: system.profile,
      auto_approve: false,
      seed: 0,
    });
    setActiveRunId(started.run_id);
    navigate(`/plans/${started.run_id}`);
  };

  const handleGenerate = async () => {
    try {
      if (files.length > 0) {
        const uploaded = await uploadMutation.mutateAsync({ files, name: planName || undefined });
        await startPlanning(uploaded.bundle_id);
      } else if (sampleId) {
        await startPlanning(sampleId);
      }
    } catch {
      // shown by the error banner below
    }
  };

  const canGenerate = !busy && (files.length > 0 || Boolean(sampleId));
  const error = uploadMutation.error || startRunMutation.error;
  const recentRuns = runsQuery.data?.runs ?? [];

  return (
    <div className="max-w-3xl mx-auto space-y-6">
      <div className="text-center space-y-1.5 pt-2">
        <h1 className="text-2xl font-semibold tracking-tight">Create a work order plan</h1>
        <p className="text-sm text-muted max-w-xl mx-auto">
          Upload your factory documents: customer POs, bill of materials, stock, routing, capacity and
          maintenance sheets. The planner reads them and builds a schedule you can review and approve.
        </p>
      </div>

      {error && <ErrorBanner title="Could not start planning" error={error} />}

      <div className="rounded-lg border border-hairline bg-surface p-5 space-y-4">
        {/* Drop zone */}
        <div
          role="button"
          tabIndex={0}
          onDragOver={(e) => {
            e.preventDefault();
            setDragActive(true);
          }}
          onDragLeave={() => setDragActive(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragActive(false);
            addFiles(e.dataTransfer.files);
          }}
          onClick={() => fileInputRef.current?.click()}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
          }}
          className={cn(
            "rounded-lg border-2 border-dashed px-6 py-10 text-center cursor-pointer transition-colors",
            dragActive
              ? "border-status-focus bg-status-focus/5"
              : "border-hairline bg-subtle/30 hover:border-strong"
          )}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.xlsx,.xls,.csv,.txt,.png,.jpg,.jpeg,.zip"
            onChange={(e) => {
              addFiles(e.target.files);
              e.target.value = "";
            }}
            className="hidden"
          />
          <UploadCloud className="h-9 w-9 text-status-focus mx-auto mb-3" strokeWidth={1.5} />
          <div className="text-sm font-semibold text-ink">Drop your documents here, or click to browse</div>
          <p className="text-xs text-muted mt-1">
            PDF (scans too), Excel, CSV, text emails, images, or one ZIP. Up to 25 files, 20 MB each.
          </p>
        </div>

        {/* Selected files */}
        {files.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-ink">
                {files.length} {files.length === 1 ? "document" : "documents"} selected
              </span>
              <button
                type="button"
                onClick={() => setFiles([])}
                className="text-muted hover:text-status-critical"
              >
                Clear all
              </button>
            </div>
            <ul className="max-h-56 overflow-y-auto space-y-1">
              {files.map((file, idx) => (
                <li
                  key={`${file.name}-${idx}`}
                  className="flex items-center justify-between gap-2 rounded border border-hairline bg-subtle/40 px-3 py-2 text-xs"
                >
                  <span className="flex items-center gap-2 min-w-0">
                    {fileIcon(file.name)}
                    <span className="truncate">{file.name}</span>
                  </span>
                  <span className="flex items-center gap-3 shrink-0">
                    <span className="text-muted">{formatBytes(file.size)}</span>
                    <button
                      type="button"
                      aria-label={`Remove ${file.name}`}
                      onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                      className="text-muted hover:text-status-critical"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </span>
                </li>
              ))}
            </ul>
            <input
              type="text"
              value={planName}
              onChange={(e) => setPlanName(e.target.value)}
              placeholder="Name this plan (optional), e.g. Polo order, week 48"
              className="w-full h-9 px-3 rounded border border-hairline bg-subtle/40 text-xs text-ink placeholder:text-faint focus:outline-none focus:border-status-focus"
            />
          </div>
        )}

        {/* Sample bundles, for demos without real documents */}
        {files.length === 0 && (
          <div className="flex flex-wrap items-center justify-center gap-2 text-xs text-muted">
            <span>No documents to hand? Try a sample set:</span>
            <select
              aria-label="Sample document set"
              value={sampleId}
              onChange={(e) => setSampleId(e.target.value)}
              className="h-8 max-w-full rounded border border-hairline bg-surface px-2 text-xs text-ink focus:outline-none focus:border-status-focus"
            >
              <option value="">Choose a sample…</option>
              {(scenariosQuery.data?.scenarios ?? []).map((s) => (
                <option key={s.bundle_id} value={s.bundle_id}>
                  {s.profile_name} · {s.scenario_name} ({s.mess_level}, {s.n_documents} files)
                </option>
              ))}
            </select>
          </div>
        )}

        <Button
          variant="primary"
          size="lg"
          disabled={!canGenerate}
          onClick={handleGenerate}
          className="w-full font-semibold"
        >
          {busy ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" strokeWidth={1.75} />
              {uploadMutation.isPending ? "Uploading documents…" : "Starting the planner…"}
            </>
          ) : (
            <>
              Generate work order plan
              <ArrowRight className="h-4 w-4" strokeWidth={1.75} />
            </>
          )}
        </Button>

        {/* Planner choice stays out of the way */}
        <details className="group text-xs">
          <summary className="cursor-pointer list-none flex items-center gap-1 text-muted hover:text-ink select-none">
            <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" />
            Advanced: planner system ({system.id})
          </summary>
          <div className="mt-3 grid grid-cols-1 sm:grid-cols-3 gap-2">
            {SYSTEM_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setSystemChoice(opt.id)}
                className={cn(
                  "text-left rounded border p-3 space-y-1 transition-colors",
                  opt.id === systemChoice
                    ? "border-status-focus bg-status-focus/[0.05]"
                    : "border-hairline bg-surface hover:border-strong"
                )}
              >
                <div className="font-semibold text-ink">{opt.title}</div>
                <div className="text-muted leading-snug">{opt.note}</div>
              </button>
            ))}
          </div>
        </details>
      </div>

      {/* Recent plans */}
      {recentRuns.length > 0 && (
        <div className="space-y-2">
          <div className="text-xs font-semibold text-muted">Recent plans</div>
          <ul className="rounded-lg border border-hairline bg-surface divide-y divide-hairline">
            {recentRuns.map((r) => {
              const s = statusLabel(r.status);
              return (
                <li key={r.run_id}>
                  <Link
                    to={`/plans/${r.run_id}`}
                    className="flex items-center justify-between gap-3 px-4 py-2.5 text-xs hover:bg-subtle/50 transition-colors"
                  >
                    <span className="min-w-0 truncate">
                      <span className="font-medium text-ink">{r.bundle_id}</span>
                      <span className="text-muted ml-2">{formatDateTime(r.created_at)}</span>
                    </span>
                    <Badge tone={s.tone}>{s.text}</Badge>
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
