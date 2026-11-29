# Project Details

**Project:** Work Order Planner
**Team:** Ai vengers, University of Moratuwa
**Competition:** Innodata AI Catalyst 2026, Manufacturing track

## Problem

Production planners in small and mid-sized factories build work orders by hand from scattered documents: BOMs, customer orders, inventory sheets, purchase orders and invoices, machine capacity data and maintenance reports. These arrive as PDFs, scans, Excel and CSV files in different formats. Reconciling them is slow and error-prone, and missed shortages or machine conflicts lead to late orders.

## Objectives

1. Read mixed-format factory documents automatically and turn them into validated, structured data.
2. Produce a feasible production work order plan that accounts for material availability, open POs, machine capacity and maintenance downtime.
3. Flag risks (shortages, due-date risk, PO and invoice mismatches, compliance gaps) before the plan is released.
4. Keep a human planner in control through an approval step.
5. Show, through a fair benchmark, whether a multi-agent design beats a single agent (same model, same tools) and human planners on plan quality, completion time and cost.

## Features

- Parallel document intake for PDFs (including scanned pages), Excel and CSV files
- Schema-validated extraction with automatic repair retry
- Material requirements planning: BOM explosion, netting against stock and open POs, shortage detection
- Constraint-based scheduling with OR-Tools CP-SAT, respecting capacity and maintenance windows
- Independent Checker agent with one revision loop
- Human-in-the-loop approval before release
- Per-run traces of every agent call, with tokens, cost and latency
- React + Vite + TypeScript industrial control UI + FastAPI backend (with `MOCK=1` mode)

## Architecture

See [Workflow.md](Workflow.md) and [PROJECT_PLAN.md](PROJECT_PLAN.md) section 2. In short: Intake Agent (parallel) → Planner Agent with `mrp_tool` and `schedule_tool` → Checker Agent (at most one revision) → human approval. Tool arguments the Planner leaves out are filled in code from Intake's extractions, and the Checker can drop unsupported flags (safety flag types are protected in code).

## Tech stack

| Area | Technology |
|---|---|
| Language | Python 3.11+ |
| Agent orchestration | LangGraph (`StateGraph`, `Send`, conditional edges, `interrupt()`, checkpointer) |
| Agent framework | LangChain (`create_agent`, middleware), `langchain-anthropic` |
| LLMs | Claude Haiku 5.5, Claude Sonnet 5.5 (Anthropic API) |
| Scheduling | Google OR-Tools (CP-SAT solver) |
| Data handling | pandas, openpyxl, pdfplumber |
| Validation | Pydantic |
| Configuration | python-dotenv |
| API layer | FastAPI, Uvicorn (`project/api/`) |
| UI | React 18, TypeScript, Vite, Tailwind CSS, Radix UI, TanStack Query, Recharts (`frontend/`) |

## Benchmark plan

| System | Description |
|---|---|
| B-H, single-agent baseline | One Claude Haiku 5.5 agent with the same tools, rules, output schema and budgets |
| M-H, multi-agent, same model | Intake, Planner and Checker all on Claude Haiku 5.5 (main comparison) |
| Human baseline | Team members who did not build the test cases plan a subset of the bundles by hand |

Both systems use the same model so the comparison isolates the architecture. The harness also has Sonnet 5.5 profiles (B-S, M-S, M-mix), but the reported benchmark runs on Haiku only, to stay within our API budget.

Metrics: plan quality (extraction accuracy, material requirements, schedule feasibility, risk detection), completion time and cost per run. Scored automatically against answer keys for synthetic factory document bundles, with a plan validator and false-flag penalties so a system cannot score well by gaming the scorer. Full plan, current results and test conditions: [PROJECT_PLAN.md](PROJECT_PLAN.md) section 4.

## AI models and tools used

As required by the competition rules, we declare every AI model and AI tool used in this project.

### In the product

| Model / tool | Provider | Used for |
|---|---|---|
| Claude Haiku 5.5 (`claude-haiku-5-5`) | Anthropic | All three agents (Intake, Planner, Checker) and the single-agent baseline in the benchmark |
| Claude Sonnet 5.5 (`claude-sonnet-5-5`) | Anthropic | Optional profiles in the harness (B-S, M-S, M-mix); not used in the reported results |
| LangGraph / LangChain | LangChain | Agent orchestration and tool-calling loop |
| OR-Tools CP-SAT | Google | Production scheduling (not an AI model; a constraint solver) |

### In development

| Tool | Provider | Used for |
|---|---|---|
| Claude (Claude Code and claude.ai) | Anthropic | AI coding assistant: research, planning documents, proposal drafting, repository scaffolding and code assistance |



## Reused components and limitations

- Reused open-source components and their licenses: [PROJECT_PLAN.md](PROJECT_PLAN.md) section 8.
- Mocked, simulated or incomplete parts (synthetic test data, auto-approval during benchmark runs, `MOCK=1` UI mode, the pending human baseline and others): [PROJECT_PLAN.md](PROJECT_PLAN.md) section 7.
