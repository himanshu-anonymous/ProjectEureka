"""Level 1 & Level 3-harness tests for reproducible benchmark runner execution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from newspaper_ocr.engines.base import BaseOCREngine, EngineDiagnostics, OCRExecutionResult
from newspaper_ocr.evaluation.manifest import compute_file_sha256, load_and_validate_manifest
from newspaper_ocr.preprocessing.pipeline import PreprocessingVariant
from newspaper_ocr.scripts.run_benchmark import run_benchmark_on_manifest

from .conftest import make_synthetic_image, make_text_pdf


class _StubEngine(BaseOCREngine):
    engine_name = "stub_harness_engine"
    supported_languages = ["mar", "eng"]

    def __init__(self, text_output: str) -> None:
        self._text = text_output

    def check_availability(self) -> Dict[str, Any]:
        return {"available": True, "reason": "stub"}

    def get_version_info(self) -> Dict[str, str]:
        return {"engine_name": self.engine_name, "engine_version": "1.0-stub", "model_version": "stub"}

    def recognize(self, image_path: Path, languages: Optional[List[str]] = None) -> OCRExecutionResult:
        return OCRExecutionResult(
            success=True,
            raw_text=self._text,
            normalized_text=self._text,
            diagnostics=EngineDiagnostics(
                engine_name=self.engine_name,
                engine_version="1.0-stub",
                model_version="stub",
                languages=languages or ["mar", "eng"],
                input_image_format="PNG",
                runtime_ms=1.0,
                mean_confidence=0.99,
                line_count=1,
            ),
        )


def test_benchmark_runner_marks_blocked_when_reference_missing(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    pytest.importorskip("PIL")
    pytest.importorskip("numpy")

    pdf_path = make_text_pdf(tmp_path / "synthetic_harness.pdf", ["Harness smoke test line"] * 12)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "dataset_name": "synthetic_harness_only",
                "authorization_owner": "Synthetic QA",
                "license_or_permission_ref": "SYNTHETIC-TEST",
                "samples": [
                    {
                        "sample_id": "synth_01",
                        "profile": "dense_marathi",
                        "publication": "Synthetic",
                        "edition_date": "2026-01-01",
                        "page_number": 1,
                        "authorization_ref": "SYNTHETIC-TEST",
                        "pdf_path": "synthetic_harness.pdf",
                        "sha256": compute_file_sha256(pdf_path),
                        "pdf_type": "text",
                        "reference_text_path": None,
                        "render_dpi": 150,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    manifest = load_and_validate_manifest(manifest_path)
    report = run_benchmark_on_manifest(
        manifest=manifest,
        work_dir=tmp_path / "out",
        engines=[_StubEngine("Harness output")],
        variants=[PreprocessingVariant.ORIGINAL, PreprocessingVariant.GRAYSCALE],
    )
    assert report["benchmark_status"] == "BLOCKED"
    assert any("missing verified reference transcription" in r for r in report["blocked_reasons"])
    assert (tmp_path / "out" / "synth_01" / "page_1_dpi150_original.png").is_file()


def test_benchmark_runner_computes_accuracy_on_synthetic_harness_fixture(tmp_path: Path) -> None:
    pytest.importorskip("fitz")
    pytest.importorskip("PIL")
    pytest.importorskip("numpy")

    pdf_path = make_text_pdf(tmp_path / "synth_complete.pdf", ["Maharashtra Bulletin 2026"] * 12)
    ref_path = tmp_path / "synth_complete_ref.txt"
    ref_path.write_text("Maharashtra Bulletin 2026", encoding="utf-8")

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "dataset_name": "synthetic_harness_only",
                "authorization_owner": "Synthetic QA",
                "license_or_permission_ref": "SYNTHETIC-TEST",
                "samples": [
                    {
                        "sample_id": "synth_ok",
                        "profile": "mixed_marathi_english",
                        "publication": "Synthetic",
                        "edition_date": "2026-01-01",
                        "page_number": 1,
                        "authorization_ref": "SYNTHETIC-TEST",
                        "pdf_path": "synth_complete.pdf",
                        "sha256": compute_file_sha256(pdf_path),
                        "pdf_type": "text",
                        "reference_text_path": "synth_complete_ref.txt",
                        "render_dpi": 150,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    manifest = load_and_validate_manifest(manifest_path)
    report = run_benchmark_on_manifest(
        manifest=manifest,
        work_dir=tmp_path / "out",
        engines=[_StubEngine("Maharashtra Bulletin 2026")],
        variants=[PreprocessingVariant.ORIGINAL],
    )
    assert report["benchmark_status"] == "COMPLETE"
    eng_entry = report["samples"][0]["variant_runs"][0]["engines"][0]
    assert eng_entry["accuracy"]["cer"]["error_rate"] == 0.0
    assert eng_entry["accuracy"]["wer"]["error_rate"] == 0.0
