# Work Order Planner

**Team Ai vengers, University of Moratuwa** · Innodata AI Catalyst 2026 (Manufacturing track)

Work Order Planner is a multi-agent system, built on LangGraph, that turns a factory's everyday documents into a production work order plan. It reads bills of materials (BOMs), customer orders, inventory sheets, purchase orders and invoices, machine capacity data and maintenance reports, works out material needs and shortages, schedules production around machine capacity and downtime, checks the plan for risks, and hands it to a human planner for approval.

> **Judges, please note: simpler systems are not weaker systems.** We kept the design minimal on
> purpose: three agents, a fixed graph, and deterministic tools for all the arithmetic. With that
> orchestration, even the cheapest model (Claude Haiku) plans well. Our single-agent Haiku
> configuration scored PQS 95.3 and passed 17 of 18 unseen test bundles at about 1.3 US cents a
> plan. The multi-agent Haiku system scored 85.8 at 2.2 cents a plan, and we report that openly.
> The whole 42-run benchmark cost USD 0.64. See [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md#what-the-results-mean).

## Why multi-agent

| Agent | Model | Job |
|---|---|---|
| Intake Agent | Claude Haiku 5.5 | Reads PDFs (including scans), Excel and CSV files in parallel and returns validated JSON |
| Planner Agent | Claude Sonnet 5.5 | Calls `mrp_tool` (material requirements) and `schedule_tool` (OR-Tools CP-SAT), then makes the judgement calls: priority, split or expedite, substitutes |
| Checker Agent | Claude Haiku 5.5 | Reviews the plan independently (`rule_check`) and can send it back to the Planner once |
| Human approval | Planner (person) | Approves or rejects the final plan with notes before release |

The models above are the product's default profile. In the benchmark every agent, and the single-agent baseline, runs on Claude Haiku 5.5 (systems B-H and M-H), so the comparison isolates the architecture. See [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md).

We benchmark this system against a single-agent baseline (same model, same tools) and against human planners, on plan quality, completion time and cost. See [docs/Workflow.md](docs/Workflow.md) and [docs/PROJECT_DETAILS.md](docs/PROJECT_DETAILS.md).

## Repository structure

```
.
├── project/
│   ├── api/               # FastAPI server + MOCK=1 sample endpoints (project/api/mocks/)
│   ├── main.py            # CLI entry point
│   └── requirements.txt   # Python dependencies
├── frontend/              # React 18 + Vite + TypeScript industrial control UI
├── tests/                 # Unit & API contract tests (pytest)
├── docs/
│   ├── Proposal.docx      # project proposal
│   ├── Workflow.md        # agent workflow diagram
│   └── PROJECT_DETAILS.md # objectives, features, tech stack, AI declaration
├── .env.example           # environment variable template (copy to .env)
└── README.md
```

## Setup

### 1. Python Backend (`project/api`)

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r project/requirements.txt
cp .env.example .env               # add ANTHROPIC_API_KEY for live (MOCK=0) runs
```

### 2. Web Frontend (`frontend/`)

```bash
cd frontend
npm install
```

## Run

### Option A: Mock Mode (`MOCK=1` — instant UI walkthrough, no API key required)

Start the FastAPI server in mock mode (port `8000`):

```bash
# macOS / Linux
MOCK=1 uvicorn project.api.app:app --reload --port 8000

# Windows PowerShell
$env:MOCK="1"; uvicorn project.api.app:app --reload --port 8000
```

In a second terminal, start the React + Vite UI (port `5173`):

```bash
cd frontend
npm run dev
```

Open `http://localhost:5173`. Whenever `MOCK=1` is active, every response carries `X-Mock: true` and the header displays an unmistakable **`MOCK DATA`** amber pill badge.

### Option B: Live Runs (`MOCK=0` — connected to `project/core/runner.py`)

```bash
# macOS / Linux
MOCK=0 uvicorn project.api.app:app --reload --port 8000

# Windows PowerShell
$env:MOCK="0"; uvicorn project.api.app:app --reload --port 8000
```

### CLI Entry Point

```bash
cd project
uv run python main.py data/bundles/dev_A_S1_clean --approve                 # multi-agent (Haiku/Sonnet mix)
uv run python main.py data/bundles/dev_A_S1_clean --approve --mode baseline # single agent
uv run python main.py data/bundles/dev_A_S1_clean --approve --fake          # fake models, no API key
```

Each run is saved in `project/runs/<run_id>/` (trace, plans, `meta.json` with tokens, cost and time).

### Score and benchmark

```bash
# score one recorded run against its bundle's answer key (writes score.json in the run folder)
uv run python -c "from evaluation.plan_scoring import score_run_dir; print(score_run_dir('project/runs/<run_id>', 'project/data/bundles/dev_A_S1_clean')['pqs'])"

uv run python -m evaluation.benchmark --fake --bundles dev                        # free dry run
uv run python -m evaluation.benchmark --bundles dev --repeats 1 --yes             # small real slice
uv run python -m evaluation.benchmark --bundles test,scale --yes                  # full benchmark
```

The benchmark writes `results/<eval_id>/` (summary.json, runs.csv, charts), which the UI's
Evaluation page shows. See `evaluation/benchmark.py` and `evaluation/plan_scoring.py` for the
scoring rules.

### API Contract Tests

```bash
pytest tests/test_api.py
```

## Team

- **Hatheem Rafee** — Multi-agent LangGraph pipeline & synthetic factory bundle generator
- **Shazan Shaheed** — Single-agent baseline, shared harness & deterministic planning tools
- **Ajey Abishek** — Evaluation scorer, benchmark orchestration & Intake model evaluation
- **Jiffry Jizfaaz** — React + Vite industrial web UI & FastAPI layer

## License

MIT (University of Moratuwa · Innodata AI Catalyst 2026)
