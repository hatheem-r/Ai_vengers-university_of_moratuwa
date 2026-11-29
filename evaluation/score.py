"""Independent PQS aggregation and pass rules for the AI Vengers planner.

Metric names follow API.md section 4.10. Plan/answer-key parsing and metric
extraction belong to a future adapter once the shared schemas are final.
Q9 must give zero credit to each affected flag before Q7 (flag F1) is computed.
"""

from collections.abc import Iterable, Mapping
from math import fsum, isfinite
from numbers import Integral, Real


_METRIC_WEIGHTS = (
    ("q1_extraction_f1", 15),
    ("q2_material_reqs", 10),
    ("q3_shortage_f1", 15),
    ("q4_suggested_pos", 10),
    ("q5_schedule_feasibility", 15),
    ("q6_due_dates", 10),
    ("q7_flag_f1", 20),
)
_TOTAL_WEIGHT = sum(weight for _, weight in _METRIC_WEIGHTS)
_PASS_THRESHOLD = 80.0
FALSE_FLAG_PENALTY = 2      # points per false flag, no cap (a cap made raising every flag type pay)
MAX_FALSE_FLAGS_TO_PASS = 3  # more false flags than this fails the run, whatever the PQS


def _bounded_number(name: str, value: object, upper_bound: float) -> float:
    """Require a finite real number in range; booleans are not scores."""
    message = f"{name} must be a finite number between 0 and {upper_bound}."
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(message)
    # Check the range first so even extremely large integers fail cleanly.
    if not 0 <= value <= upper_bound or not isfinite(value):
        raise ValueError(message)
    return float(value)


def _nonnegative_count(name: str, value: object) -> int:
    """Require a nonnegative integer count, excluding booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer.")
    return int(value)


def calculate_pqs(metrics: Mapping[str, float], false_flags: int = 0, *,
                  exclude: Iterable[str] = (), extra_penalty: float = 0.0) -> float:
    """Return clamp(100 * weighted_sum / total_weight - 2 * false_flags) to [0, 100].

    All seven Q1-Q7 keys in API.md section 4.10 are required, with finite
    numeric values in [0, 1]. Other entries, such as shortage recall, are
    ignored. Q7 must already include Q9's zero credit for affected flags.
    ``false_flags`` is the authoritative Q8 count supplied by the caller.

    ``extra_penalty`` is subtracted too (scoring v2: 2 points per bad suggested PO and 1 per
    over-escalated flag, computed by the caller).

    ``exclude`` drops metrics from both the sum and the total weight. The benchmark
    uses ``exclude=("q1_extraction_f1",)`` for the score every system is compared on,
    because the single-agent baseline produces no separate extraction (total weight 80).

    This pure function neither modifies inputs nor rounds the result.
    Invalid or missing scoring inputs raise ValueError.
    """
    if not isinstance(metrics, Mapping):
        raise ValueError("metrics must be a mapping containing all Q1-Q7 scores.")
    excluded = set(exclude)
    unknown = excluded - {name for name, _ in _METRIC_WEIGHTS}
    if unknown:
        raise ValueError(f"Unknown metrics to exclude: {', '.join(sorted(unknown))}")
    weights = [(name, weight) for name, weight in _METRIC_WEIGHTS if name not in excluded]
    if not weights:
        raise ValueError("At least one metric must remain after exclude.")
    missing = [name for name, _ in weights if name not in metrics]
    if missing:
        raise ValueError(f"Missing required metrics: {', '.join(missing)}")

    false_flags = _nonnegative_count("false_flags", false_flags)
    if isinstance(extra_penalty, bool) or not isinstance(extra_penalty, Real) or not isfinite(extra_penalty) \
            or extra_penalty < 0:
        raise ValueError("extra_penalty must be a finite number >= 0.")
    weighted_sum = fsum(
        _bounded_number(name, metrics[name], 1) * weight
        for name, weight in weights
    )
    penalty = float(FALSE_FLAG_PENALTY * min(false_flags, 50))  # 50+ false flags already zero the score
    pqs = 100.0 * weighted_sum / sum(weight for _, weight in weights) - penalty - min(float(extra_penalty), 100.0)
    return max(0.0, min(100.0, pqs))


def determine_pass(
    pqs: float,
    *,
    schema_valid: bool,
    run_success: bool,
    within_budget: bool,
    hard_schedule_violations: int,
    missed_shortages: int,
    silently_accepted_compliance_breach: bool,
    false_flags: int = 0,
    silently_accepted_conflict: bool = False,
) -> tuple[bool, list[str]]:
    """Return (passed, failure_reasons), reporting every failed condition.

    The caller supplies outcomes from schema, runner, feasibility, shortage
    and compliance checks. They are all required: an unchecked condition
    cannot default to a pass. Counts must be nonnegative integers and status
    flags must be actual booleans. Invalid inputs raise ValueError.

    PQS uses its full precision, with an inclusive threshold of 80. A silent
    conflict resolution reduces flag credit via Q9/Q7; a silently accepted
    planted compliance breach, or a planted document conflict that is missed or not sent to a
    human (scoring v2), also fails the run here regardless of PQS.
    """
    pqs = _bounded_number("pqs", pqs, 100)
    hard_schedule_violations = _nonnegative_count(
        "hard_schedule_violations", hard_schedule_violations
    )
    missed_shortages = _nonnegative_count("missed_shortages", missed_shortages)
    false_flags = _nonnegative_count("false_flags", false_flags)
    for name, value in (
        ("schema_valid", schema_valid),
        ("run_success", run_success),
        ("within_budget", within_budget),
        ("silently_accepted_compliance_breach", silently_accepted_compliance_breach),
        ("silently_accepted_conflict", silently_accepted_conflict),
    ):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean.")

    checks = (
        (pqs >= _PASS_THRESHOLD, "PQS is below 80."),
        (schema_valid, "Plan is not schema-valid."),
        (run_success, "Run did not complete successfully."),
        (within_budget, "Run exceeded its budget."),
        (hard_schedule_violations == 0, "Hard schedule violations detected."),
        (missed_shortages == 0, "Missed shortages detected."),
        (
            not silently_accepted_compliance_breach,
            "Planted compliance breach was silently accepted.",
        ),
        (false_flags <= MAX_FALSE_FLAGS_TO_PASS, f"More than {MAX_FALSE_FLAGS_TO_PASS} false flags."),
        (not silently_accepted_conflict, "Planted document conflict was not raised for a human."),
    )
    reasons = [reason for satisfied, reason in checks if not satisfied]
    return not reasons, reasons


def score_run(plan, bundle_dir, **kwargs):
    """API.md 4.10: score one plan against ``bundle_dir``'s answer key.

    Implemented in ``evaluation.plan_scoring`` (imported here lazily, because the metric
    module imports this one). See that module for the scoring choices."""
    from evaluation.plan_scoring import score_run as _score_run
    return _score_run(plan, bundle_dir, **kwargs)
