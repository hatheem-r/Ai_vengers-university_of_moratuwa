# Work Order Planner

**Team Ai vengers, University of Moratuwa** · Innodata AI Catalyst 2026 (Manufacturing track)

Work Order Planner is a multi-agent system, built on LangGraph, that turns a factory's everyday documents into a production work order plan. It reads bills of materials (BOMs), customer orders, inventory sheets, purchase orders and invoices, machine capacity data and maintenance reports, works out material needs and shortages, schedules production around machine capacity and downtime, checks the plan for risks, and hands it to a human planner for approval.

> **Judges, please note: simpler systems are not weaker systems.** We kept the design minimal on
> purpose: three agents, a fixed graph, and deterministic tools for all the arithmetic. With that
> orchestration, even the cheapest model (Claude Haiku) plans well. Our single-agent Haiku
> configuration scored PQS 95.3 and passed 17 of 18 unseen test bundles at about 1.3 US cents a
> plan. The multi-agent Haiku system scored 85.8 at 2.2 cents a plan, and we report that openly.
> The whole 42-run benchmark cost USD 0.64. See [docs/PROJECT_PLAN.md](docs/PROJECT_PLAN.md#what-the-results-mean).

**Demo video:** [project-demo.mp4](project-demo.mp4) (5.5 min, captions).

## Contents

- [Walkthrough guide (start here)](#walkthrough-guide-start-here)
- [Why multi-agent](#why-multi-agent)
- [Setup](#setup) and [Run](#run)
- [MVP test results](#mvp-test-results-29-nov-2026)
- [Team](#team)

## Walkthrough guide (start here)

About 10 minutes in mock mode, or 20 to 30 minutes with real models. Commands are for Windows
PowerShell; macOS/Linux equivalents are in [Setup](#setup) and [Run](#run).

### Step 1. Install (once)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r project/requirements.txt
cd frontend; npm install; cd ..
copy .env.example .env      # live mode only: put your ANTHROPIC_API_KEY in .env
```

### Step 2. Start the API and the web app (two terminals)

```powershell
# Terminal 1: API. MOCK=1 = canned plan, no key, no cost. MOCK=0 = real Claude models.
$env:MOCK="1"; uvicorn project.api.app:app --port 8000
```

```powershell
# Terminal 2: web app
cd frontend; npm run dev
```

Open **http://localhost:5173**. In mock mode an amber **MOCK DATA** badge shows in the header; in
live mode it does not. Check `http://localhost:8000/api/v1/health` if the page shows a red banner.

### Step 3. Give it a factory's documents

Use the ready-made document sets in [`judge_kit/`](judge_kit/README.md). Each zip is one fictional
factory's paperwork for one planning day:

| Zip | Factory | What to watch for |
|---|---|---|
| `1_apparel_material_shortage.zip` | Garment exporter (Odoo) | Sizes a fabric/trim shortage and suggests a purchase order. **Start here.** |
| `2_steel_furniture_machine_breakdown.zip` | Steel furniture (SAP B1) | Reschedules around a machine that is down for repair |
| `3_tea_packing_supplier_delay.zip` | Tea packer (Tally) | Catches a supplier's delay email and the risk to the due date |
| `4_apparel_messy_scans_machine_breakdown.zip` | Garment exporter | Reads scanned, stamped, handwritten paperwork |

1. On **Create a work order plan**, drag in all the files from one unzipped folder (or drop the
   `.zip` itself), or pick a set from **Choose a sample…**.
2. Optional: type a plan name. Under **Advanced** choose the planner system: *Multi-agent,
   cost-optimised* (default), *Multi-agent, all Sonnet*, or *Single-agent baseline*.
3. Click **Generate work order plan**.

### Step 4. Watch the agents work

The progress page ticks through **Reading your documents** (the Intake agent, one reader per
document in parallel, with an "n of 11" counter) → **Building the plan** (Planner with the
material and scheduling tools) → **Checking the plan** (independent Checker) → **Ready for your
review**. Live runs took about 1 minute in our tests (up to 4 on big sets); you can refresh the
page and it carries on. **Show technical details** opens the per-agent view.

### Step 5. Read the plan

- **Summary cards and "Why this plan"**: work orders, late orders, shortages, issues, and the
  Planner's reasoning in plain English.
- **Work orders**: one row per customer order line, with quantity, start/finish, due date and
  on-time/late. Expand a row for its issues and source citations.
- **Machine schedule**: a Gantt chart per machine; maintenance downtime is hatched.
- **Materials**: needed vs in stock vs on order vs short, plus suggested purchase orders.
- **Issues**: every flag (shortage, machine down, supplier delay, mismatch…) with severity and the
  document, sheet/page and value it came from.
- **Export**: Excel (CSV), PDF (print) and JSON buttons at the top right.

### Step 6. Stay in control: request changes, then approve

1. Type a note such as *"Do not use overtime on Saturday"* and click **Request changes**. The
   Planner and Checker run again and a new version appears ("version 2 of 2"). Switch versions
   with the dropdown. You can do this as many times as you like.
2. Type an optional note and click **Approve plan**. The badge turns to **Approved** and the plan
   is locked (no more changes).

### Step 7. Look under the hood (header → Details)

- **Run metrics**: agent stepper, time, tokens, cost, call counts. Sample sets also show a
  **PQS** (plan quality score out of 100) because they have an answer key.
- **Trace & logs**: every agent step, model call, tool call and hand-off; click an event for its
  JSON, or download the whole trace as `.jsonl`.
- **Compare**: run the multi-agent system and the single-agent baseline on the same sample side
  by side.
- **Evaluation**: the benchmark dashboard (latest `results/eval_*`).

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
├── judge_kit/             # 4 ready-to-upload factory document sets (see the walkthrough)
├── tests/                 # Unit & API contract tests (pytest)
│   └── e2e/               # browser + live checks for docs/MVP_MANUAL_TEST.md
├── results/               # benchmark outputs (summary.json, runs.csv, charts)
├── demo/                  # scripts that build project-demo.mp4
├── project-demo.mp4       # demo video
├── docs/
│   ├── Proposal.docx      # project proposal
│   ├── PROJECT_PLAN.md    # plan, results, risks, disclosures
│   ├── MVP_MANUAL_TEST.md # manual test checklist (results below)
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

## MVP test results (29 Nov 2026)

We ran the full [MVP manual test checklist](docs/MVP_MANUAL_TEST.md) twice: once in mock mode
and once against the real models (live, default **M-mix** system), on Windows 11 with Edge.
Most steps were driven by a browser script, [`tests/e2e/mvp_checklist.py`](tests/e2e/mvp_checklist.py);
the live API-only scenarios are in [`tests/e2e/live_scenarios.py`](tests/e2e/live_scenarios.py);
the rest were checked by hand (noted below).
Live checks: **13 runs (plans and revisions), USD 1.71 in total.**

**Summary: of the 54 checks, 50 pass, 2 partly pass (4.9, 6.5) and 2 fail (1.5, 6.9).** One
problem found during testing, corrupted sample PDFs on Windows, is fixed in this commit; the
rest are listed under [Issues found](#issues-found).

| Area | Checks | Mock | Live | Notes |
|---|---|---|---|---|
| 0 Setup | 0.1 health · 0.2 page + MOCK badge · 0.3 theme · 0.4 console | ✅ | ✅ | 0.4: the only console error is a missing `favicon.ico` (cosmetic) |
| 1 Upload | 1.1 drag 11 files · 1.2 remove/re-add · 1.3 file picker · 1.4 `.zip` · 1.6 sample · 1.7 Advanced (M-mix/M-S/B) · 1.8 disabled when empty | ✅ | ✅ | |
| | 1.5 plan name | ❌ | ❌ | **Bug A**: the name is saved but never shown |
| 2 Progress | 2.1 redirect · 2.2 steps tick in order · 2.3 refresh resumes · 2.4 plan opens by itself | ✅ | ✅ | Live plan ready in 54 to 77 s |
| 3 Plan view | 3.1 summary · 3.2 work orders · 3.3 expand · 3.4 Gantt · 3.5 materials · 3.6 issues · 3.8 export | ✅ | ✅ | 3.8: Excel (CSV) and JSON download; PDF opens the print dialog (checked by hand) |
| | 3.7 citations are true | n/a | ✅ | Shortage flag cites 722.92 kg on hand and 136.26 kg reserved (stock file: 433.75 + 289.17, 136.26) and 0.255 kg/pc + 5% wastage (BOM) |
| 4 Feedback loop | 4.1 empty note blocked · 4.2 revising · 4.3 new version · 4.4 version dropdown · 4.5 second revision · 4.7 approve · 4.8 locked, API 409 | ✅ | ✅ | |
| | 4.3 / 4.6 plan follows the note | n/a | ✅ | "No Saturday overtime" → regular hours only. "Use the alternate supplier" → flags that no document names one (no invented supplier). "Finish 10 days earlier" → `needs_approval` with the best feasible date, no invented times |
| | 4.9 Recent plans | ⚠️ | ⚠️ | Status is correct; the name shows as the bundle id (Bug A) |
| 5 Details | 5.1 metrics · 5.2 PQS badge only on sample sets · 5.3 hand-offs · 5.4 `.jsonl` · 5.5 compare · 5.6 evaluation · 5.7 old links | ✅ | ✅ | Sample `A_S1_clean`: M-mix and baseline both **PQS 98.6 PASS**; trace shows Intake → Planner → Checker → approval; compare shows M-mix $0.08 vs baseline $0.16 |
| 6 Errors | 6.1 `.docx` · 6.2 `answer_key.json` · 6.3 bad zip · 6.4 26 files · 6.10 phone width (390 px) | ✅ | ✅ | Clear messages for each |
| | 6.5 only the customer PO | n/a | ⚠️ | Ends as **Planning failed** with Try again (allowed), but the message is technical (`SchemaRepairFailed…`), and the preferred outcome, a plan that flags the missing data, does not happen |
| | 6.6 unrelated receipt | n/a | ✅ | 0 work orders, `missing_field` flag |
| | 6.7 API stopped | ✅ | | "Could not load this plan" banner within 6 s. Retry after restart is only meaningful live (mock keeps runs in memory) |
| | 6.8 invalid API key | n/a | ✅ | Run ends **Failed** with "invalid x-api-key", no endless spinner |
| | 6.9 unknown run id | ❌ | ❌ | **Bug B**: grey loading boxes forever, no "not found" message |
| 7 Other bundles | 7.1 steel machine down · 7.2 tea supplier delay · 7.3 messy scans · 7.4 single agent + Request changes | n/a | ✅ | 7.1 moves laser cutting off the down `LAS-01` to alternate `PRS-01`. 7.2 `supplier_delay` cites the supplier email, plus `due_date_risk`. 7.3 reads the scanned PO right (3,240 pcs, ex-factory 17 Dec). 7.4 baseline revises to v2 |

### Issues found

| | Issue | Status |
|---|---|---|
| **Fixed** | On Windows clones, Git's `core.autocrlf` rewrote 145 of the 151 generated PDFs (they are plain text inside), so every **sample set** failed live with `PdfminerException: Unexpected EOF`. The judge-kit zips were not affected. | Fixed by [`.gitattributes`](.gitattributes) (documents marked binary). Clones made before this fix: re-clone, or delete the PDFs under `project/data/bundles/` and run `git checkout -- project/data/bundles` |
| **Bug A** | The plan name typed on the New plan page is stored (`bundle_meta.json`) but Recent plans and the plan header show the bundle id (`up_…`). | Open: `NewPlanPage.tsx` renders `r.bundle_id`; the run list API does not return the bundle name |
| **Bug B** | `/plans/<unknown id>` shows loading boxes forever. | Open: `useRunStatus` keeps polling every 2 s while there is no data, so the 404 never reaches the error banner |
| **Bug C** | A PO-only upload fails instead of returning a plan that flags missing data, and the failure message is developer jargon. | Open |
| Minor | No `favicon.ico` (404 in the console). | Open |

### Re-run the checks

```powershell
pip install playwright                               # uses the installed Microsoft Edge
python tests/e2e/mvp_checklist.py --out test-results/mvp       # sections 0-6 in the browser (API + web app running)
python tests/e2e/live_scenarios.py --out test-results/live     # live only: 6.5, 6.6, 7.1-7.4 (costs API credit)
```

Each script writes `results.json` and a screenshot per step. `test-results/` is not committed.

## Team

- **Hatheem Rafee** — Multi-agent LangGraph pipeline & synthetic factory bundle generator
- **Shazan Shaheed** — Single-agent baseline, shared harness & deterministic planning tools
- **Ajey Abishek** — Evaluation scorer, benchmark orchestration & Intake model evaluation
- **Jiffry Jizfaaz** — React + Vite industrial web UI & FastAPI layer

## License

MIT (University of Moratuwa · Innodata AI Catalyst 2026)
