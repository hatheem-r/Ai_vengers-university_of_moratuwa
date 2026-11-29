"""Connects the Intake model evaluation harness to the real Intake agent.

- ``document_cases(bundle_dirs)`` builds ``DocumentCase`` rows from development bundles:
  each document in ``inputs/`` with its expected extraction from ``extraction_key.json``,
  ``messy`` from the bundle's mess level and ``scanned`` from the manifest's
  ``scanned_doc`` defects (or an image file). Test bundles are refused.
- ``intake_extractor(path, model_id)`` is the extractor the harness calls. It runs
  ``multi_agent.intake.extract_document`` (the same call, prompt and schema repair the
  Intake agent uses in a run) and returns ``extraction``, ``schema_valid`` and ``cost_usd``.

Prediction and key are both put through ``core.schemas.parse_extracted_document`` and
compared on ``doc_type``, ``fields`` and ``lines``, so field F1 compares like with like.

Cost comes from the price table in ``core/tracing.py``. A model with no price there is
an error row (register its price with ``tracing.register_price`` first), so a candidate is
never compared on a cost of zero by mistake.

Example (needs ANTHROPIC_API_KEY; real calls cost money)::

    from evaluation.model_eval.harness import Candidate, evaluate_candidates, select_candidate
    from evaluation.model_eval.intake_adapter import document_cases, intake_extractor
    cases = document_cases(sorted(Path("project/data/bundles").glob("dev_*")))
    result = evaluate_candidates([Candidate("Haiku 5.5", "claude-haiku-5-5"),
                                  Candidate("Sonnet 5.5", "claude-sonnet-5-5")],
                                 cases, intake_extractor, enforce_project_minimums=False)
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from evaluation._core import ensure_project_on_path, schemas, tracing
from evaluation.model_eval.harness import DocumentCase

COMPARED_KEYS = ("doc_type", "fields", "lines")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
ALLOWED_PREFIXES = ("dev_",)


def comparable(document: Any) -> dict[str, Any]:
    """The part of an extracted document that is scored: doc_type, fields and lines."""
    if not isinstance(document, BaseModel):
        document = schemas.parse_extracted_document(document)
    dumped = document.model_dump(mode="json")
    return {key: dumped[key] for key in COMPARED_KEYS if key in dumped}


def document_cases(bundle_dirs: Iterable[Path], *, allowed_prefixes: tuple[str, ...] = ALLOWED_PREFIXES
                   ) -> list[DocumentCase]:
    """One case per document in each bundle's extraction key. Only development bundles
    (``dev_`` by default) are accepted: the 18 test bundles must never be used here."""
    cases: list[DocumentCase] = []
    for bundle in bundle_dirs:
        bundle = Path(bundle)
        if not bundle.name.startswith(allowed_prefixes):
            raise ValueError(f"{bundle.name}: only {', '.join(allowed_prefixes)} bundles may be used "
                             "for the Intake model evaluation (never the test bundles).")
        key = json.loads((bundle / "extraction_key.json").read_text(encoding="utf-8"))
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        scanned_docs = {d.get("document") for d in manifest.get("defects_applied", [])
                        if d.get("defect") == "scanned_doc"}
        messy = manifest.get("mess_level") == "messy"
        for doc in key["documents"]:
            name = doc["document"]
            path = bundle / "inputs" / name
            if not path.is_file():
                raise ValueError(f"{bundle.name}: {name} is in the extraction key but not in inputs/")
            cases.append(DocumentCase(
                document_id=f"{bundle.name}/{name}",
                path=path,
                extraction_key=comparable(doc),
                messy=messy,
                scanned=name in scanned_docs or path.suffix.lower() in IMAGE_SUFFIXES,
            ))
    return cases


def intake_extractor(path: Path, model_id: str) -> dict[str, Any]:
    """Extract one document with the real Intake call and report its cost from the trace."""
    ensure_project_on_path()
    from core.harness import RunContext
    from multi_agent.intake import extract_document

    trace = tracing.MemoryTrace()
    ctx = RunContext(run_id=f"model_eval:{model_id}:{Path(path).name}",
                     config=schemas.RunConfig(mode="multi_agent"), emit_fn=trace)
    document = extract_document(path, model=model_id, ctx=ctx)
    issues = getattr(document, "issues", None) or []
    costs = [e.cost_usd for e in trace.events if e.type == "llm_call"]
    if not costs:
        raise RuntimeError("no LLM call was traced for this document")
    if any(c is None for c in costs):
        raise ValueError(f"no price for {model_id} in core/tracing.py PRICES; register it first")
    return {
        "extraction": comparable(document),
        "schema_valid": not any(str(issue).startswith("schema_invalid") for issue in issues),
        "cost_usd": float(sum(costs)),
    }
