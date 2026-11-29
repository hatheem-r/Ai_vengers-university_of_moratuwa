# MVP manual test checklist

Run this top to bottom before submission. Tick each box only when the "Working looks like" column is true.
Time needed: about 15 min in mock mode, 30 to 40 min live (live costs roughly $0.03 to $0.15 per plan with the default M-mix system).

## 0. Setup

Two terminals, from the repo root.

```bash
# Terminal 1: API (start with MOCK=1 first, then repeat sections 1-6 with MOCK=0)
MOCK=1 uv run uvicorn project.api.app:app --reload --port 8000
# live: put ANTHROPIC_API_KEY in .env, then
MOCK=0 uv run uvicorn project.api.app:app --reload --port 8000

# Terminal 2: frontend
cd frontend && npm run dev      # http://localhost:5173
```

| # | Check | Working looks like |
|---|---|---|
| 0.1 | `curl localhost:8000/api/v1/health` | `{"status":"ok","mock":true/false,...}` and `mock` matches the mode you started |
| 0.2 | Open http://localhost:5173 | New plan page loads, no red error banner. In mock mode an amber **MOCK DATA** pill shows in the header; in live mode it does not |
| 0.3 | Toggle theme in header | Light/dark switch works, text stays readable |
| 0.4 | Browser dev tools console | No red errors on load |

## 1. Upload documents (New plan page, `/`)

| # | Check | Working looks like |
|---|---|---|
| 1.1 | Drag the 11 files from `judge_kit/1_apparel_material_shortage.zip` (unzipped) onto the drop zone | All files listed with the right icon (sheet, PDF, image) and a remove (x) button each |
| 1.2 | Remove one file with x, then add it back | List updates both ways |
| 1.3 | Click the drop zone and use the file picker instead | Same result as drag and drop |
| 1.4 | Upload the **.zip itself** (one file) | Accepted; the run later shows all 11 documents in the Intake step (zip is flattened server side) |
| 1.5 | Type a plan name | Name appears later in Recent plans and on the plan page |
| 1.6 | Pick a sample from "Choose a sample..." instead of uploading | Generate button becomes active without any upload |
| 1.7 | Open **Advanced** | Shows M-mix (default, recommended), M-S, B. Leave M-mix for the main pass |
| 1.8 | Nothing selected | **Generate work order plan** stays disabled |

## 2. Plan generation progress (`/plans/:runId`)

| # | Check | Working looks like |
|---|---|---|
| 2.1 | Click Generate | Redirects to `/plans/run_...` and shows "Preparing your work order plan" |
| 2.2 | Watch the steps | Intake (with a per-file count/list), Planner, Checker, Human approval tick from pending to spinner to done in order |
| 2.3 | Refresh the browser mid-run | Progress resumes on the same run, nothing restarts |
| 2.4 | Finish | Page switches to the plan view by itself (no manual refresh). Live: usually 1 to 4 minutes |

## 3. Plan view

| # | Check | Working looks like |
|---|---|---|
| 3.1 | Summary + "Why this plan" | Plain-English summary that names the order(s), due date and the main problem (for bundle 1: a fabric/trim shortage) |
| 3.2 | **Work orders** tab | One row per order line: item code, qty, start/end, due date, on-time/late. Qty matches the customer PO in the uploaded files |
| 3.3 | Expand a work order | Related issues and their source citations (file name + page/sheet/cell) show |
| 3.4 | **Machine schedule** tab | Gantt renders, bars inside working hours (08:00 to 19:00), maintenance downtime hatched, no bar overlaps on one machine |
| 3.5 | **Materials** tab | Required vs on hand vs shortfall per material; a suggested PO for each real shortage, qty at least the shortfall |
| 3.6 | **Issues** tab | Flags (shortage, machine_down, supplier_delay, conflict, ...) each with severity, message and a source citation. No pile of trivial nitpicks |
| 3.7 | Open a cited source | The cited file/value really says what the flag claims (spot check 2 flags against the actual xlsx/pdf) |
| 3.8 | Export Excel/CSV, PDF, JSON | Each downloads, opens, and contains the same WOs/POs as the screen |

## 4. Human feedback loop (the important one)

| # | Check | Working looks like |
|---|---|---|
| 4.1 | Click **Request changes** with an empty note | Blocked with a message asking for notes (no request sent) |
| 4.2 | Note: "Do not use overtime on Saturday" (or "Split the order across two lines") then Request changes | Page goes back to progress with "Revising the plan with your notes"; Planner and Checker re-run |
| 4.3 | Revised plan | Header shows "version 2 of 2"; the plan visibly reflects the note (or the Issues tab explains why it can't, e.g. due date then at risk) |
| 4.4 | Version dropdown | Switch between v1 and v2; both load, v2 marked (latest) |
| 4.5 | Second revision, e.g. "Order the shortage material from the alternate supplier" | v3 appears; loop works more than once |
| 4.6 | A contradictory note, e.g. "Finish 10 days earlier" | Plan does not invent impossible times; it flags due_date_risk / capacity instead |
| 4.7 | **Approve plan** with a note | Badge turns to Approved, "Your approval note: ..." shows, Approve/Request buttons disappear |
| 4.8 | Try to act again after approval (refresh, look for buttons; or `curl -X POST .../runs/<id>/approval -d '{"decision":"approve"}' -H 'content-type: application/json'`) | No buttons; API answers 409 `not_awaiting_approval` |
| 4.9 | Recent plans list on `/` | Run shows with its status (Approved / Waiting for review / Failed) and opens on click |

## 5. Details section (header > Details)

| # | Check | Working looks like |
|---|---|---|
| 5.1 | Run metrics `/details/run/:id` | Agent stepper, elapsed time, tokens, cost (live: non-zero $), LLM/tool call counts, live feed |
| 5.2 | PQS badge | Shows "PQS xx/100 PASS/FAIL" **only for sample sets** (they have an answer key). Uploaded files show no score; that is expected |
| 5.3 | Trace & logs `/details/run/:id/trace` | Timeline of events; filter "handoffs" shows Intake to Planner to Checker hand-offs (rule 02 evidence); clicking an event shows its JSON payload |
| 5.4 | Download `.jsonl` | File downloads, one JSON event per line |
| 5.5 | Compare `/details/compare` | Pick a sample bundle, start multi-agent and baseline, both appear side by side with quality/time/cost |
| 5.6 | Evaluation `/details/evaluation` | Benchmark dashboard loads latest `results/eval_*` summary (after tonight's run finishes it should show the test+scale result) |
| 5.7 | Old links `/run/<id>`, `/compare`, `/evaluation` | Redirect to the new pages |

## 6. Error cases

| # | Check | Working looks like |
|---|---|---|
| 6.1 | Upload a `.docx` or `.exe` | Red banner "Could not start planning": Unsupported file extension |
| 6.2 | Upload a file named `answer_key.json` (or `state.json`) | Rejected: Reserved file name (protects against leaking keys) |
| 6.3 | Upload a corrupted zip (rename any .txt to .zip) | Rejected: Invalid zip archive |
| 6.4 | Upload more than 25 files | Rejected: Too many files |
| 6.5 | Upload **only** the customer PO PDF (missing BOM, stock, routing) | Run still finishes, but Issues tab clearly flags missing data / needs_approval; it must NOT invent stock or routings. If it fails, the page shows "Planning failed" with a readable message, not a blank screen |
| 6.6 | Upload an unrelated PDF/photo (e.g. a receipt) | Plan says nothing to plan / flags it; no fake work orders |
| 6.7 | Stop the API while on a plan page | "Could not load this plan" banner with Retry; Retry works after restarting the API |
| 6.8 | Live mode with no/invalid API key | Run ends as Failed with a clear message, not stuck on a spinner forever |
| 6.9 | Open `/plans/run_doesnotexist` | Not found message, app does not crash |
| 6.10 | Phone width (dev tools, 390px) | Upload, plan and approve all usable, no sideways scroll |

## 7. Repeat across bundles and systems (live, light)

| # | Check | Working looks like |
|---|---|---|
| 7.1 | Bundle 2 (steel, machine breakdown) | machine_down flag; affected operation moved off the down machine or after repair |
| 7.2 | Bundle 3 (tea, supplier delay; includes a supplier email .txt) | supplier_delay flag citing the email; due_date_risk if late |
| 7.3 | Bundle 4 (messy, scanned PDF) | Intake still reads the scanned PO (qty and due date correct) |
| 7.4 | One run with Advanced = B (single agent) | Works end to end including Request changes |

## 8. Before you hand it in

- [ ] All of 0 to 6 pass in mock mode, and 1 to 4 + 6.5 + 6.8 pass live.
- [ ] Note anything that fails in the project plan's disclosures section (rule 05).
- [ ] `judge_kit/` zips contain inputs only (no answer_key / extraction_key / state / manifest).
