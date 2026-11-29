# Work Order Planner — Web Frontend (`frontend/`)

Industrial SCADA/MES-inspired React + Vite + TypeScript control interface for **Work Order Planner** (Team Ai vengers, University of Moratuwa).

## Stack

- **Framework:** React 18 + TypeScript + Vite
- **Styling:** Tailwind CSS + Radix UI primitives (`@radix-ui/react-dialog`, `tabs`, `tooltip`)
- **Motion:** Framer Motion (`150ms–200ms` transitions)
- **State & Polling:** TanStack Query v5 (`2s` live run & trace polling)
- **Charts & Scheduling:** Recharts (Evaluation benchmarks) + custom interactive horizontal `MachineGantt` with hatched maintenance downtime and overtime overlays
- **Icons:** `lucide-react` (`1.5px` stroke)

## Routes

The main flow is two screens: upload documents, then review and approve the plan. Everything technical
lives under **Details** in the header, so a planner never has to see it.

| Route | View | Purpose |
|---|---|---|
| `/` | **New plan** | Drag-and-drop factory documents (or pick a sample set), then *Generate work order plan*. Planner system (`M-mix` default, `M-S`, `B`) sits under *Advanced*. Recent plans listed below. |
| `/plans/:runId` | **Plan** | Simple progress while the planner runs, then the plan: summary, why this plan, Work orders, Machine schedule (Gantt), Materials & suggested POs, Issues with source citations, export (Excel/PDF/JSON), and Approve / Request changes. |
| `/details/run/:runId` | Details · **Run metrics** | Agent pipeline stepper, elapsed time, tokens, cost, LLM/tool calls, score (PQS) and live execution feed |
| `/details/run/:runId/trace` | Details · **Trace & logs** | Filterable JSONL hand-off timeline, JSON payload inspector, `.jsonl` download |
| `/details/compare` | Details · **Compare systems** | Multi-agent vs. single-agent baseline on the same bundle |
| `/details/evaluation` | Details · **Evaluation** | Benchmark dashboard (`summary.json`) |

Old links (`/run/:id`, `/run/:id/review`, `/run/:id/trace`, `/compare`, `/evaluation`) redirect to the new routes.

## Quick Start

```bash
npm install
npm run dev       # http://localhost:5173 (connects to http://localhost:8000/api/v1)
npm run build     # Type-checks with tsc -b and produces production bundle in dist/
```

Set `VITE_API_BASE_URL` if running the FastAPI backend on a non-default host/port.
