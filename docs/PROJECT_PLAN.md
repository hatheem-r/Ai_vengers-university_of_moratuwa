# Project Plan and MVP Report

**Project:** Work Order Planner · **Team:** Ai vengers, University of Moratuwa
**Event:** Innodata AI Catalyst 2026, Manufacturing track · **Version:** MVP, 29 Nov 2026

This document is the MVP project plan: architecture, agents, benchmark plan, milestones, risk
analysis, and the disclosures rules 03 and 05 ask for. Details live in the linked documents:
[Workflow.md](Workflow.md) (agent flow), [PROJECT_DETAILS.md](PROJECT_DETAILS.md) (features,
stack, AI tools), [BASELINE_FAIRNESS.md](BASELINE_FAIRNESS.md) (single agent vs multi-agent),
[API.md](API.md) (API and plan schema), [../evaluation/human/protocol.md](../evaluation/human/protocol.md)
(human baseline) and [../project/data/README.md](../project/data/README.md) (test data).

> **Judges, please note: two findings from the test + scale benchmark (42 live runs, 29 Nov).**
>
> 1. **Simpler systems are not weaker systems.** We chose a minimal design on purpose: three
>    agents in a fixed graph, with deterministic tools (MRP, CP-SAT scheduler, rule check) doing
>    all the arithmetic. With that orchestration, the *simplest* system we built, one agent on
>    the cheapest model (Claude Haiku), scored **PQS 95.3 and passed 17 of 18 unseen test
>    bundles at about 1.3 US cents a plan**. Quality came from the orchestration and the tools,
>    not from agent count or model size.
> 2. **Cheap models are enough when the orchestration is right.** Both benchmarked systems
>    run on Haiku. The fixes we made to the orchestration on 27-29 Nov (tool inputs filled from
>    Intake's extractions, flag rules, Checker pruning) moved the Haiku multi-agent system from PQS
>    70.9 to 94.8 on the dev bundles without a bigger model. The whole 42-run benchmark cost
>    USD 0.64.
>
> We report honestly that the multi-agent system (M-H, 85.8) did **not** beat the single agent
> (B-H, 95.3) on these synthetic bundles. It won no bundle, tied 9 of 18 and lost 9. It is still
> what we would deploy. It gives a checkable extraction for every document, an independent Checker,
> parallel reading and a hand-off trace a planner can audit. Our next test is whether that
> separation pays off on documents that are harder than ours: real factory layouts, more
> documents than one context holds, and longer horizons.
> Details: [section 4, Results](#test-and-scale-results-29-nov) and
> [section 4, What the results mean](#what-the-results-mean).

## 1. Problem and goal

Production planners in small and mid-sized factories build work orders by hand from scattered
documents: customer POs, bills of materials, routings, stock reports, capacity plans,
maintenance logs, supplier POs, invoices and emails, as PDFs, scans and spreadsheets in
different ERP formats. The goal is a system that turns these documents into a feasible,
explained work-order plan with its risks flagged, which a human planner approves, and a fair
benchmark that shows whether a multi-agent design does this better than a single agent and
than people.

## 2. Architecture

A fixed LangGraph workflow with explicit edges (no LLM routing):

```
documents --Send--> Intake x N (parallel) --> Planner <--> mrp_tool, schedule_tool
                                                 |
                                              Checker (rule_check + review, max 1 revision)
                                                 |
                                       human approval (interrupt) --reject with notes--> Planner
```

- **Deterministic tools do the arithmetic.** `mrp_tool` explodes BoMs, nets stock and open
  POs and computes shortages and suggested POs; `schedule_tool` (OR-Tools CP-SAT) schedules
  every operation against capacity, shifts, holidays, downtime and WIP; `rule_check` checks a
  plan against hard rules. Agents decide; tools compute.
- **Validated hand-offs.** Every Intake output, tool input and plan is a Pydantic model
  (`project/core/schemas.py`); invalid output gets one repair retry.
- **Human in the loop.** The plan stops at an approval step; a rejection's notes become
  binding constraints for the next plan.
- **Observability.** Every agent call, tool call and hand-off is a trace event with tokens,
  cost and latency (`results/<eval>/run_folders/<run>/trace.jsonl`), shown in the UI.
- **Product.** FastAPI backend (`project/api/`) and a React UI: upload documents, watch
  progress, review the plan (work orders, machine schedule, materials, issues), approve or
  request changes. Logs, traces and evaluation are under Details. `MOCK=1` runs the UI
  without a model.

### Why a minimal design

We kept the multi-agent system as small as it could be and still give each agent one job: three
agents, a fixed graph with explicit edges, at most one Checker revision, and no agent-to-agent
chat or LLM routing. Every extra agent adds a hand-off, and every hand-off can lose
information, add latency and cost tokens. We chose to put the effort into the orchestration
(validated schemas, deterministic tools, filling tool inputs from extractions, explicit flag
rules) rather than into more agents. **A simpler system is not a weaker system.** The benchmark
supports this (section 4): the simplest configuration reached PQS 95 on a model that costs about
a cent per plan.

## 3. Agents

| Agent | Job | Tools | Output |
|---|---|---|---|
| Intake (one per document, in parallel) | Classify the document and extract it into its schema (15 document types), with units, dates and codes normalised | page images and text for PDFs and scans, tables for spreadsheets | one validated extraction per file |
| Planner | Decide the work orders (one per customer-PO line), quantities, mappings of buyer codes, overtime, alternate work centres; write flags, assumptions and rationale | `mrp_tool`, `schedule_tool`; arguments it leaves out are filled from Intake's extractions | a draft that is assembled with the chosen tool runs into a `WorkOrderPlan` |
| Checker | Review the plan: run `rule_check`, check every flag has evidence and asks for an action, send the plan back once, remove flags that ask no action (never shortages, delays, machine-down, late orders or planted conflicts) | `rule_check` | pass / revise, issues, dropped flags |
| Human planner | Approve or reject with notes | the UI | the released plan |

The single-agent baseline is one agent with the same model, the same tools, the same
instructions (the three agents' prompts combined) and the same budgets. See
[BASELINE_FAIRNESS.md](BASELINE_FAIRNESS.md) for every difference, stated openly.

## 4. Benchmark plan

### Systems

| ID | What | Models |
|---|---|---|
| **B-H** | single-agent baseline | Claude Haiku 5.5 |
| **M-H** | multi-agent (Intake, Planner, Checker) | Claude Haiku 5.5 for every agent |
| human | team members who did not build the test data, Excel and a calculator only | - |

B-H and M-H use the same model, so the comparison measures the architecture, not the model.
The Sonnet systems (B, M-S, M-mix) are implemented and were run on the first dev bundles, but
the benchmark uses the Haiku pair because of a USD 5 budget for paid runs.

### Data and sample sizes

| Set | Bundles | Use |
|---|---|---|
| test | 18 (apparel 8, furniture 5, tea 5; 5 clean, 8 typical, 5 messy) covering 9 scenarios: normal, rush, shortage, breakdown, supplier delay, conflicting documents, capacity overload, combined shock, overtime compliance breach | the reported result; never used for tuning |
| scale | 3 (1, 3 and 5 customer orders, same factory) | scalability: latency, tokens, cost and quality against workload |
| dev | 10 | tuning only (not reported as the result) |
| human | 6 test bundles (A_S3, A_S8, A_S9, B_S5, C_S1, C_S6), 2 participants | human baseline |

Each bundle has 11 to 15 documents in three ERP styles (Odoo, SAP Business One, Tally), with
realistic mess (scans, rotated pages, renamed headers, pack units, missing values) and a hidden
answer key from an independent solver. Runs: 1 repeat per system on test and scale
(42 runs), a second repeat if time allows; LLM output is not deterministic, so the report gives
the mean and spread per bundle.

### Test conditions

- Same machine, same code version and prompts for both systems (`prompt_version` is traced).
- Per-run budget: 40 LLM calls, 600,000 tokens, 600 s. A run over budget fails.
- The first plan is approved automatically, so human review time is not in the latency.
- A failed run scores 0. API outages (credit, network) are marked `infrastructure`, retried,
  and left out of the means; the count is reported.
- Cost = tokens x the provider's list price; latency = wall-clock per run.

### Metrics (scoring v2)

The Plan Quality Score (PQS, 0-100) is computed by code against the answer key:
Q2 material requirements, Q3 shortages, Q4 suggested POs, Q5 schedule feasibility, Q6 due
dates, Q7 flags (weights 10/15/10/15/10/20). Q2, Q4 and Q7 are F1 scores, so extra rows, POs
and flags cost points. Penalties: 2 points per false flag (no cap), 2 per suggested PO that
covers no shortage or orders more than 1.5x the shortfall, 1 per flag sent to a human that the
plan already resolves. Q1 (extraction F1) is reported for the multi-agent system only.

A run **passes** at PQS >= 80 with a valid plan, no hard schedule violation, no missed
shortage, at most 3 false flags, and no planted conflict or compliance breach left unflagged.
A plan validator built from the hidden truth also fails a plan that does not plan each
customer PO in full, skips a routing step, gives an operation less than 90% of its standard
time inside working hours, or claims a finish or lateness its operations do not show.

The scorer was attacked before use (`tests/test_scoring_attacks.py`): raising every flag type,
one-minute operations, round-the-clock work, claiming on-time finishes, one-unit work orders,
huge POs, dropped operations and duplicated work orders all fail on every bundle, while every
answer key scores 100.

Also reported: pass rate, run success rate, cost per run, latency, tokens, Checker verdicts,
results by scenario and mess level, and the human time and cost (hours x a cited wage).

### Results so far (dev set, tuning only)

Partial live run on 4 dev bundles, 29 Nov (`results/eval_20261129_124748`, 20 runs):

| System | Runs | Mean PQS | Pass | False flags / run | Cost / run |
|---|---|---|---|---|---|
| B-H | 11 | 96.9 | 10 | 0.0 | $0.013 |
| M-H | 9 | 94.8 | 8 | 0.6 | $0.024 |

Before the Step C fixes (27 Nov, 7 bundles) M-H scored 70.9 against B-H 93.1; the fixes
(Intake-filled tool inputs, flag discipline, Checker pruning, customer-PO quantity rule) and
the shared prompt rules lifted both systems to near the ceiling on these bundles.

### Test and scale results (29 Nov)

Run `results/eval_20261129_165317`: 18 test + 3 scale bundles, B-H and M-H, 1 repeat, 42 runs.
All 42 runs completed, with 0 run failures and 0 infrastructure failures. Total cost was USD 0.64.

| System | Runs | Mean PQS (sd) | Pass | False flags / run | Cost / run | Median latency | Tokens / run |
|---|---|---|---|---|---|---|---|
| **B-H** single agent, Haiku | 18 test | **95.3** (7.8) | **17/18** | 0.33 | $0.013 | 61 s | 178k |
| **M-H** multi-agent, Haiku | 18 test | 85.8 (17.4) | 15/18 | 1.28 | $0.022 | 77 s | 169k |

Paired by bundle (tie = within 2 points), M-H against B-H: 0 wins, 9 ties, 9 losses, mean
difference -9.5 points. The Wilcoxon test was not computed because scipy was missing.
M-H Intake extraction F1 (Q1) is 0.70.

By mess level (mean PQS, B-H / M-H): clean 91.1 / 75.2 (5 bundles), typical 98.2 / 92.9 (8),
messy 94.9 / 85.0 (5).

Scalability (scale bundles, same factory, 1 run each):

| Orders | B-H PQS | B-H latency | B-H cost | M-H PQS | M-H latency | M-H cost |
|---|---|---|---|---|---|---|
| 1 | 100 | 45 s | $0.010 | 98.0 | 61 s | $0.018 |
| 3 | 100 | 76 s | $0.015 | 96.0 | 81 s | $0.026 |
| 5 | 100 | 91 s | $0.018 | 90.8 | 447 s | $0.037 |

Failed runs: B-H failed 1 (B_S5_clean, 66.3: one customer PO left unplanned, two false
due-date flags). M-H failed 3: B_S5_clean (57.1, two POs unplanned), A_S7_clean (42.8, a false
shortage and a missed capacity overload) and A_S4_messy (49.3, a false shortage). The M-H
5-order latency includes one slow model call. One sample per bundle is small, so treat
differences under about 5 points as noise.

### What the results mean

- **Simpler is not weaker.** The single agent with the same tools and prompts was the best
  system on every measure: quality, pass rate, cost and latency. That is evidence for our
  design choice. Orchestration (schemas, deterministic tools, rules) carries the quality. More
  agents, or a bigger model, do not.
- **Cheap models are enough.** Both systems ran on Claude Haiku 5.5 at 1 to 2 US cents a
  plan. On the dev bundles, earlier Sonnet runs scored about the same (94 to 100) at USD 0.10
  to 0.39 a run, roughly 10 to 20 times the cost.
- **Where the multi-agent system lost, and why.** Most of M-H's lost points come from
  information lost at the Intake-to-Planner hand-off. The Planner works from extracted JSON
  (Q1 0.70), not the raw documents, so a misread stock line becomes a false shortage
  (A_S4, A_S7). This is the cost of splitting work across agents, and it is why we kept the
  number of hand-offs to a minimum.
- **Why we still build multi-agent.** Splitting the work gives a checkable extraction for every
  document, which a human can correct. It also gives an independent Checker, parallel reading of
  many documents, and a trace of every hand-off (rule 02). Our hypothesis, **not yet shown by
  this data**, is that this separation pays off when documents outgrow one context: real
  factory layouts, dozens of documents, or longer horizons. Our bundles have 10 to 15 documents,
  so a single Haiku context still holds all of them. Testing that is the next phase (section 5).
- **Human baseline:** not run yet (section 5).

## 5. Milestones

| Date | Milestone | Status |
|---|---|---|
| 20 Nov | Proposal submitted | done |
| 21-22 Nov | Shared schemas, runner, synthetic data generator, first bundles | done |
| 23-26 Nov | Real tools (MRP, CP-SAT scheduler, rule check), multi-agent graph, baseline, API, UI | done |
| 27 Nov | First live runs; scorer and tool fixes; Haiku system pair; 7 harder dev bundles | done |
| 28-29 Nov | Scoring v2 (gaming-resistant), Step C agent fixes, test + scale benchmark run, MVP | done |
| 30 Nov - 2 Dec | Human baseline sessions (6 bundles, 2 participants); second benchmark repeat | planned |
| 3 Dec | Freeze code and prompts; full report (PQS, cost, latency, scalability, human vs agents) | planned |
| 4-6 Dec | Demo script, slides, rehearsal; held-out document layout check and a larger-document bundle (does multi-agent pay off when documents outgrow one context?) | planned |
| 7 Dec | Finale, Colombo | - |

## 6. Risk analysis

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Results hold for synthetic data only; a real factory's layout may be misread (silent wrong shortages) | high | high | Disclosed. Three ERP styles with renamed headers and scans; Intake prompts name no ERP or header; Checker and `rule_check` re-check; human approval before release. Next phase: a held-out fourth layout and real public sample documents |
| The benchmark can be gamed (flag spam, fake finish dates) | medium | high | Scoring v2 with F1 lists, uncapped penalties, a validator from hidden truth, and an attack test suite that must fail |
| Small sample and non-deterministic models | high | medium | 18 test bundles over 9 scenarios and 3 mess levels; repeats; per-bundle spread and run counts reported; no claim beyond the data |
| The multi-agent system does not beat the baseline on easy bundles (both near 100) | high | medium | Report it as measured; compare on scale bundles and by scenario, where one context gets crowded; report cost and traceability too |
| Budget (USD 5 for paid runs) | high | medium | Haiku pair for both systems; `--max-spend` stop; fake models for all wiring tests; resumable runs |
| API outage or credit exhaustion mid-run | medium | medium | `infrastructure` error code, retried and excluded from means; two in a row stop the run; same command resumes |
| Human baseline participants unavailable | medium | medium | Written protocol, template workbook and scorer ready; 3 bundles per person minimum; shortfall reported as a limitation |
| Fairness challenged (multi-agent got extra help) | medium | high | Same model, tools, prompts and budgets; every architectural difference listed in BASELINE_FAIRNESS.md; prompt fixes reach both systems |
| Over-flagging causes alert fatigue for planners | medium | medium | Flags must name an action; precision is scored; Checker removes flags that ask no action |
| Model or tool error produces an infeasible plan | low | high | CP-SAT schedule, `rule_check`, validator; plans are never released without approval |
| Factory data privacy | medium | medium | Systems read only the bundle's `inputs/` folder; documents go only to the model API; keys in `.env`, never committed |
| One maintainer for most of the code | high | medium | Tests (700+), fake-model runs and documentation so others can run and present it |

## 7. Disclosures (rule 05): mocked, simulated or incomplete parts

- **All test data is synthetic.** Documents, factories, suppliers and answer keys come from our
  generator (`project/data/generator/`), in three ERP styles. Evidence for the document formats
  is in `project/data/EVIDENCE.md`.
- **Answer keys come from a simple greedy solver**; a plan that beats the key on a due date is
  not penalised.
- **Approval is automatic in the benchmark** (first plan approved); the approval step is real
  in the UI.
- **Benchmark models:** the reported comparison uses Claude Haiku 5.5 for both systems; results
  may differ with other models. The Sonnet configurations are implemented but not benchmarked.
- **Human baseline:** planned for 30 Nov - 2 Dec; until then the report has no human results.
- **Mock mode:** the UI can run with `MOCK=1` (canned plan and trace, no model) for demos.
- **MVP checklist (29 Nov, mock + live):** 50 of 54 checks pass. Open issues: the typed plan
  name is not shown (Recent plans and plan header show the bundle id), an unknown run id shows
  loading boxes instead of "not found", and a PO-only upload fails with a technical message
  instead of a plan that flags the missing data. Details in the README, "MVP test results".
- **Known tool limits:** supplier lead times are not in the documents, so suggested POs carry no
  supplier timing unless documents give it; overtime is decided per work centre for the whole
  horizon; lunch breaks are not modelled in the scheduler; suggested PO quantities are not
  rounded to pack sizes.
- **Conventions:** stock is unusable only by its status (hold) or expiry, not by free-text
  remarks; the customer PO quantity wins over an internal sales confirmation.
- **Not yet done:** Intake model comparison against other providers, held-out document layouts,
  persistent run storage (runs are kept in memory and in result folders).

## 8. Reused components (rule 03)

| Component | Use | License |
|---|---|---|
| LangGraph, LangChain, langchain-anthropic | agent graph, tool-calling loop, model client | MIT |
| Anthropic Claude API (Haiku 5.5, Sonnet 5.5) | the agents | commercial API |
| Google OR-Tools (CP-SAT) | scheduling | Apache 2.0 |
| pandas, openpyxl, pdfplumber | reading spreadsheets and PDFs | BSD / MIT |
| Pydantic | schemas and validation | MIT |
| FastAPI, Uvicorn, python-multipart, httpx | API layer | MIT / BSD |
| React, TypeScript, Vite, Tailwind CSS, Radix UI, TanStack Query, Recharts | UI | MIT |
| reportlab, Pillow | generating the synthetic PDFs and scans | BSD / HPND |
| pytest | tests | MIT |

All agent logic, prompts, tools, scorer, data generator and UI were written by the team, with
Claude (Claude Code and claude.ai) as an AI coding assistant, as declared in
[PROJECT_DETAILS.md](PROJECT_DETAILS.md).

## 9. How to reproduce

```
uv pip install -r project/requirements.txt
uv run python -m pytest -q tests && (cd project && uv run python -m pytest -q tests)
uv run python -m evaluation.benchmark --fake --bundles dev                    # free dry run
uv run python -m evaluation.benchmark --bundles test,scale --systems B-H,M-H \
    --repeats 1 --max-tokens 600000 --max-spend 1.2 --yes                    # paid (~USD 0.8)
uv run python -m evaluation.benchmark --eval-id <id> --report-only            # rebuild the report
```
