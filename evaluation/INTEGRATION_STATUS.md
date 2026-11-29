# Evaluation Integration Status

## Implemented and tested

- PQS aggregation and mandatory pass rules.
- Configurable schedule feasibility checks.
- Deterministic Q1-Q9 metric foundation and integrated scoring from temporary records.
- Provider-neutral Intake model evaluation harness and measured selection rule.
- Restartable benchmark planning, attempt persistence, trace aggregation, and budget checks.
- Explicit 1, 3, and 5-order scalability orchestration.
- Human evaluation protocol, Excel input template, converter, elapsed-time calculation, and sourced-rate cost calculation.
- API.md section 4.9 report generation, CSV output, paired comparisons, conditional Wilcoxon testing, and SVG charts.

## Integrated (29 Nov 2026)

- `project/core/schemas.py`, `runner.py` and the B and M systems run end to end, with real traces, budgets and costs.
- Answer keys, extraction keys and factory calendars (including holidays) for the 10 dev, 18 test and 3 scale bundles.
- Scoring v2: F1 for material requirements and suggested POs, false-flag and bad-PO penalties, and a plan validator (`plan_scoring.validate_plan`). `tests/test_scoring_attacks.py` checks that gaming attacks fail.
- Live runs on the dev bundles with Claude Haiku 5.5 (`claude-haiku-5-5`) for B-H and M-H. Results and test conditions: `docs/PROJECT_PLAN.md` section 4.

## Still open

- Test + scale benchmark run and its report.
- Human baseline sessions and the documented hourly-rate source.

## Safety boundaries

- No model winner, human result or performance improvement is claimed beyond the measured runs reported in `docs/PROJECT_PLAN.md`.
- Test doubles and report fixtures exist only in tests and are labelled mock.
- Benchmark orchestration does not read answer keys. The future runner adapter must enforce the team rule that agents receive only each bundle's `inputs/` directory.
- Q9 gives zero Q7 credit to silently resolved planted conflicts and compliance breaches. A silently accepted planted compliance breach is also a mandatory run failure under the agreed pass conditions.

## Contract decisions (settled)

- Units, calendars (shifts, holidays, downtime), capacities and material-ready dates follow `project/core/schemas.py` and `docs/API.md`.
- Records, shortages, POs and flags are matched one to one as in `evaluation/plan_scoring.py`.
- Model identifiers are the verified Anthropic ids in `project/core/models.py`.
