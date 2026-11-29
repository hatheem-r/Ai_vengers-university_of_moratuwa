"""The Intake model evaluation wired to the real Intake call (fake models, no API key)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from evaluation._core import PROJECT_DIR, tracing
from evaluation.metrics import field_level_f1
from evaluation.model_eval.harness import Candidate, evaluate_candidates, select_candidate
from evaluation.model_eval.intake_adapter import document_cases, intake_extractor

BUNDLES = PROJECT_DIR / "data" / "bundles"
DEV = sorted(BUNDLES.glob("dev_*"))


@pytest.fixture()
def fake_intake(monkeypatch):
    """Returns install(bundle): Intake answers from that bundle's extraction key, priced like
    Haiku 5.5. (File names repeat across bundles, so install one bundle at a time.)"""
    from multi_agent import fakes
    monkeypatch.setitem(tracing.PRICES, "fake-intake", tracing.PRICES["claude-haiku-5-5"])

    def install(bundle: Path) -> None:
        fakes.install(extraction_key=json.loads((bundle / "extraction_key.json").read_text()))

    install(DEV[0])
    yield install
    fakes.uninstall()


def test_cases_come_from_dev_bundles_with_messy_and_scanned_marked():
    cases = document_cases(DEV)
    n_docs = sum(len(json.loads((b / "extraction_key.json").read_text())["documents"]) for b in DEV)
    assert len(cases) == n_docs and len({c.document_id for c in cases}) == len(cases)
    scanned = {c.document_id for c in cases if c.scanned}
    assert "dev_C_S5_messy/daily_packing_log_2026-12-05.jpg" in scanned
    assert "dev_C_S5_messy/supplier_invoice_TI-26-2404.pdf" in scanned
    assert all(c.messy == c.document_id.split("/")[0].endswith("_messy") for c in cases)
    assert all(set(c.extraction_key) <= {"doc_type", "fields", "lines"} for c in cases)


def test_test_bundles_are_refused():
    with pytest.raises(ValueError, match="never the test bundles"):
        document_cases([BUNDLES / "A_S1_clean"])


def test_extractor_runs_the_real_intake_call_and_reports_cost(fake_intake):
    case = next(c for c in document_cases(DEV[:1]) if c.document_id.endswith(".pdf"))
    result = intake_extractor(case.path, "claude-haiku-5-5")
    assert result["schema_valid"] is True
    assert result["cost_usd"] > 0
    assert field_level_f1(result["extraction"], case.extraction_key)["f1"] == 1.0


def test_unpriced_model_is_an_error_row_not_a_free_candidate(monkeypatch, fake_intake):
    monkeypatch.delitem(tracing.PRICES, "fake-intake")
    cases = document_cases(DEV[:1])[:2]
    result = evaluate_candidates([Candidate("x", "claude-haiku-5-5")], cases, intake_extractor,
                                 enforce_project_minimums=False)
    assert all("no price" in row["error"] for row in result["documents"])


def test_full_evaluation_and_selection_on_dev_documents(fake_intake):
    for bundle in DEV:
        fake_intake(bundle)
        cases = document_cases([bundle])
        result = evaluate_candidates([Candidate("Haiku 5.5", "claude-haiku-5-5")], cases, intake_extractor,
                                     enforce_project_minimums=False)
        summary = result["candidates"][0]
        assert summary["failed_documents"] == 0, result["documents"]
        assert summary["f1"] == pytest.approx(1.0), bundle.name
        assert select_candidate(result)["candidate"] == "Haiku 5.5"
