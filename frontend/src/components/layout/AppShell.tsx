import React from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  Factory,
  GitCompare,
  ListTree,
  Moon,
  Plus,
  SlidersHorizontal,
  Sun,
} from "lucide-react";
import { useMockDetector, useRunsList } from "@/api/hooks";
import { useAppStore } from "@/state/appStore";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/Badge";

/**
 * Two areas:
 *  - the main flow (upload documents -> work order plan), which has no extra navigation;
 *  - an optional "Details" section (run metrics, trace, compare, evaluation) for people
 *    who want to see how the system worked. It has its own tab bar and run picker.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  const { activeRunId, setActiveRunId, theme, toggleTheme } = useAppStore();
  const { isMock, backendOnline } = useMockDetector();
  const location = useLocation();
  const inDetails = location.pathname.startsWith("/details");

  return (
    <div className="min-h-screen bg-canvas text-ink flex flex-col">
      <header className="h-14 border-b border-hairline bg-surface sticky top-0 z-30">
        <div className="h-full max-w-[1280px] mx-auto px-4 sm:px-6 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2.5 min-w-0">
            <div className="h-8 w-8 rounded bg-status-focus text-white flex items-center justify-center shrink-0">
              <Factory className="h-4 w-4" strokeWidth={1.75} />
            </div>
            <div className="truncate">
              <div className="text-sm font-semibold tracking-tight leading-none">Work Order Planner</div>
              <div className="text-[11px] text-muted mt-0.5 hidden sm:block">
                Upload documents, get a production plan
              </div>
            </div>
          </Link>

          <div className="flex items-center gap-2">
            {/* Competition rule 05: synthetic data must be labelled as such */}
            {isMock ? (
              <Badge tone="mock" className="px-2 py-1 text-[11px] tracking-wide uppercase">
                <AlertTriangle className="h-3.5 w-3.5" strokeWidth={2} />
                Mock data
              </Badge>
            ) : !backendOnline ? (
              <Badge tone="critical" mono>
                API offline
              </Badge>
            ) : null}

            <NavLink
              to="/"
              end
              className={({ isActive }) =>
                cn(
                  "hidden sm:inline-flex items-center gap-1.5 h-8 px-3 rounded text-xs font-medium border transition-colors",
                  isActive
                    ? "border-status-focus/30 bg-status-focus/10 text-status-focus"
                    : "border-hairline text-ink hover:bg-subtle"
                )
              }
            >
              <Plus className="h-3.5 w-3.5" strokeWidth={1.75} />
              New plan
            </NavLink>

            <NavLink
              to="/details"
              title="Run metrics, logs, cost, latency and evaluation"
              className={cn(
                "inline-flex items-center gap-1.5 h-8 px-3 rounded text-xs font-medium border transition-colors",
                inDetails
                  ? "border-status-focus/30 bg-status-focus/10 text-status-focus"
                  : "border-transparent text-muted hover:text-ink hover:bg-subtle"
              )}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.5} />
              Details
            </NavLink>

            <button
              onClick={toggleTheme}
              aria-label="Toggle light or dark theme"
              title={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
              className="h-8 w-8 rounded border border-hairline bg-subtle flex items-center justify-center text-muted hover:text-ink transition-colors"
            >
              {theme === "light" ? (
                <Moon className="h-3.5 w-3.5" strokeWidth={1.5} />
              ) : (
                <Sun className="h-3.5 w-3.5" strokeWidth={1.5} />
              )}
            </button>
          </div>
        </div>
      </header>

      {inDetails && <DetailsBar activeRunId={activeRunId} setActiveRunId={setActiveRunId} />}

      <main className="flex-1 w-full max-w-[1280px] mx-auto px-4 sm:px-6 py-6">
        <AnimatePresence mode="wait">
          <motion.div
            key={location.pathname}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16, ease: "easeOut" }}
          >
            {children}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}

function DetailsBar({
  activeRunId,
  setActiveRunId,
}: {
  activeRunId: string;
  setActiveRunId: (id: string) => void;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  const runsQuery = useRunsList(undefined, 15);
  const p = location.pathname;
  const onRunPage = p.startsWith("/details/run/");
  const onTrace = onRunPage && p.endsWith("/trace");

  const tabs = [
    { to: `/details/run/${activeRunId}`, label: "Run metrics", icon: Activity, active: onRunPage && !onTrace },
    { to: `/details/run/${activeRunId}/trace`, label: "Trace & logs", icon: ListTree, active: onTrace },
    { to: "/details/compare", label: "Compare systems", icon: GitCompare, active: p.startsWith("/details/compare") },
    { to: "/details/evaluation", label: "Evaluation", icon: BarChart3, active: p.startsWith("/details/evaluation") },
  ];

  return (
    <div className="border-b border-hairline bg-surface/60 no-print">
      <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-2 flex flex-wrap items-center justify-between gap-3">
        <nav className="flex flex-wrap items-center gap-1">
          <Link
            to={`/plans/${activeRunId}`}
            className="inline-flex items-center gap-1.5 rounded px-2.5 py-1.5 mr-2 text-xs font-semibold border border-status-focus bg-status-focus text-white hover:bg-blue-700 transition-colors"
          >
            <ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.75} />
            Back to work order plan
          </Link>
          {tabs.map((t) => {
            const Icon = t.icon;
            return (
              <Link
                key={t.label}
                to={t.to}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded px-2.5 py-1.5 text-xs font-medium border transition-colors",
                  t.active
                    ? "bg-status-focus/10 text-status-focus border-status-focus/25"
                    : "text-muted hover:text-ink hover:bg-subtle border-transparent"
                )}
              >
                <Icon className="h-3.5 w-3.5" strokeWidth={1.5} />
                {t.label}
              </Link>
            );
          })}
        </nav>

        {onRunPage && runsQuery.data?.runs && runsQuery.data.runs.length > 0 && (
          <label className="flex items-center gap-1.5 text-xs">
            <span className="text-muted">Run:</span>
            <select
              aria-label="Select run"
              value={activeRunId}
              onChange={(e) => {
                const nextId = e.target.value;
                setActiveRunId(nextId);
                navigate(onTrace ? `/details/run/${nextId}/trace` : `/details/run/${nextId}`);
              }}
              className="h-7 rounded border border-hairline bg-subtle px-2 font-mono text-[11px] text-ink focus:outline-none focus:border-status-focus"
            >
              {!runsQuery.data.runs.some((r) => r.run_id === activeRunId) && (
                <option value={activeRunId}>{activeRunId}</option>
              )}
              {runsQuery.data.runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.bundle_id} · {r.system_id} · {r.status} ({r.run_id.slice(-4)})
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
    </div>
  );
}
