import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppStoreProvider, useAppStore } from "@/state/appStore";
import { GlobalErrorBoundary } from "@/components/ui/ErrorBoundary";
import { AppShell } from "@/components/layout/AppShell";
import { NewPlanPage } from "@/pages/NewPlanPage";
import { PlanPage } from "@/pages/PlanPage";
import { LiveRunPage } from "@/pages/LiveRunPage";
import { TracePage } from "@/pages/TracePage";
import { ComparePage } from "@/pages/ComparePage";
import { EvaluationPage } from "@/pages/EvaluationPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      staleTime: 2_000,
    },
  },
});

/** Sends /details/run and /details/trace to the run the user last opened. */
function ActiveRunRedirect({ suffix = "" }: { suffix?: string }) {
  const { activeRunId } = useAppStore();
  return <Navigate to={`/details/run/${activeRunId}${suffix}`} replace />;
}

/** Keeps old bookmarks (/run/:id, /run/:id/review, /run/:id/trace) working. */
function LegacyRunRedirect({ target }: { target: "plan" | "trace" }) {
  const { runId } = useParams<{ runId: string }>();
  return (
    <Navigate to={target === "plan" ? `/plans/${runId}` : `/details/run/${runId}/trace`} replace />
  );
}

export function App() {
  return (
    <GlobalErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <AppStoreProvider>
          <BrowserRouter>
            <AppShell>
              <Routes>
                {/* Main flow: upload documents, get a work order plan */}
                <Route path="/" element={<NewPlanPage />} />
                <Route path="/plans/:runId" element={<PlanPage />} />

                {/* Optional Details section: run metrics, trace, compare, evaluation */}
                <Route path="/details" element={<ActiveRunRedirect />} />
                <Route path="/details/run" element={<ActiveRunRedirect />} />
                <Route path="/details/run/:runId" element={<LiveRunPage />} />
                <Route path="/details/trace" element={<ActiveRunRedirect suffix="/trace" />} />
                <Route path="/details/run/:runId/trace" element={<TracePage />} />
                <Route path="/details/compare" element={<ComparePage />} />
                <Route path="/details/evaluation" element={<EvaluationPage />} />

                {/* Old routes */}
                <Route path="/run/:runId" element={<LegacyRunRedirect target="plan" />} />
                <Route path="/run/:runId/review" element={<LegacyRunRedirect target="plan" />} />
                <Route path="/run/:runId/trace" element={<LegacyRunRedirect target="trace" />} />
                <Route path="/compare" element={<Navigate to="/details/compare" replace />} />
                <Route path="/evaluation" element={<Navigate to="/details/evaluation" replace />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </AppShell>
          </BrowserRouter>
        </AppStoreProvider>
      </QueryClientProvider>
    </GlobalErrorBoundary>
  );
}
