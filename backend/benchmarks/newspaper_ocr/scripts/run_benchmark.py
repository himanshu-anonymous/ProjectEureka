"""Reproducible Phase 1 Newspaper OCR Benchmark Runner.

Executes:
  Manifest validation
  -> PyMuPDF inspection & text-layer usability decision
  -> Page rendering (preserving original image)
  -> Preprocessing variants (original, grayscale, contrast, adaptive_threshold)
  -> Candidate OCR engines (Tesseract mar+eng, PaddleOCR PP-OCRv5)
  -> Unicode NFC normalization
  -> Reference comparison (CER / WER) & resource telemetry
  -> JSON report generation

Refuses to fabricate accuracy metrics if authorized samples or verified
reference transcriptions are absent.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Sequence

from ..engines.base import BaseOCREngine
from ..engines.paddle_engine import PaddleOCREngine
from ..engines.tesseract_engine import TesseractOCREngine
from ..evaluation.manifest import DatasetManifest, ManifestValidationError, load_and_validate_manifest
from ..evaluation.metrics import compute_cer, compute_wer
from ..evaluation.normalization import NormalizationRuleSet, normalize_nfc
from ..pdf.inspector import inspect_pdf_page, render_pdf_page
from ..preprocessing.pipeline import PreprocessingVariant, apply_preprocessing


DEFAULT_VARIANTS: List[PreprocessingVariant] = [
    PreprocessingVariant.ORIGINAL,
    PreprocessingVariant.GRAYSCALE,
    PreprocessingVariant.CONTRAST,
    PreprocessingVariant.ADAPTIVE_THRESHOLD,
]


def run_benchmark_on_manifest(
    manifest: DatasetManifest,
    work_dir: Path,
    engines: Sequence[BaseOCREngine],
    variants: Sequence[PreprocessingVariant] = DEFAULT_VARIANTS,
    force_ocr_for_text_pdfs: bool = True,
) -> Dict[str, Any]:
    """Run full benchmark pipeline over validated manifest entries."""
    norm_rules = NormalizationRuleSet()
    sample_reports: List[Dict[str, Any]] = []
    blocked_reasons: List[str] = []

    for sample in manifest.samples:
        sample_out_dir = work_dir / sample.sample_id
        sample_out_dir.mkdir(parents=True, exist_ok=True)

        inspection = inspect_pdf_page(sample.pdf_path, page_number=sample.page_number)
        original_png = sample_out_dir / f"page_{sample.page_number}_dpi{sample.render_dpi}_original.png"
        rendered = render_pdf_page(
            sample.pdf_path,
            output_path=original_png,
            page_number=sample.page_number,
            dpi=sample.render_dpi,
        )

        ref_text = ""
        has_ref = sample.has_reference_transcription()
        if has_ref and sample.reference_text_path is not None:
            ref_text = normalize_nfc(sample.reference_text_path.read_text(encoding="utf-8"))
        else:
            blocked_reasons.append(f"{sample.sample_id}: missing verified reference transcription")

        text_layer_eval: OptionalDict = None
        if has_ref and ref_text.strip() and inspection.extracted_text.strip():
            tl_cer = compute_cer(ref_text, inspection.extracted_text, rules=norm_rules)
            tl_wer = compute_wer(ref_text, inspection.extracted_text, rules=norm_rules)
            text_layer_eval = {
                "cer": asdict(tl_cer),
                "wer": asdict(tl_wer),
            }

        variant_runs: List[Dict[str, Any]] = []
        should_run_ocr = force_ocr_for_text_pdfs or not inspection.use_embedded_text
        if should_run_ocr:
            for variant in variants:
                var_path = (
                    original_png
                    if variant == PreprocessingVariant.ORIGINAL
                    else sample_out_dir / f"page_{sample.page_number}_{variant.value}.png"
                )
                prep = apply_preprocessing(original_png, var_path, variant)

                engine_results: List[Dict[str, Any]] = []
                for engine in engines:
                    res = engine.recognize(prep.output_path)
                    accuracy: OptionalDict = None
                    if res.success and has_ref and ref_text.strip():
                        cer = compute_cer(ref_text, res.normalized_text, rules=norm_rules)
                        wer = compute_wer(ref_text, res.normalized_text, rules=norm_rules)
                        accuracy = {
                            "cer": asdict(cer),
                            "wer": asdict(wer),
                        }
                    elif not res.success:
                        blocked_reasons.append(
                            f"{sample.sample_id}/{variant.value}/{engine.engine_name}: {res.error}"
                        )

                    # Save raw & normalized outputs to isolated work_dir (never repo)
                    raw_out_path = sample_out_dir / f"{engine.engine_name}_{variant.value}_raw.txt"
                    norm_out_path = sample_out_dir / f"{engine.engine_name}_{variant.value}_nfc.txt"
                    raw_out_path.write_text(res.raw_text, encoding="utf-8")
                    norm_out_path.write_text(res.normalized_text, encoding="utf-8")

                    engine_results.append(
                        {
                            "engine": engine.engine_name,
                            "success": res.success,
                            "error": res.error,
                            "diagnostics": asdict(res.diagnostics),
                            "accuracy": accuracy,
                            "raw_output_path": str(raw_out_path),
                            "normalized_output_path": str(norm_out_path),
                        }
                    )

                variant_runs.append(
                    {
                        "variant": variant.value,
                        "preprocessing": {
                            "width_px": prep.width_px,
                            "height_px": prep.height_px,
                            "file_size_bytes": prep.file_size_bytes,
                            "preprocessing_ms": prep.preprocessing_ms,
                            "settings": prep.settings,
                        },
                        "engines": engine_results,
                    }
                )

        sample_reports.append(
            {
                "sample_id": sample.sample_id,
                "publication": sample.publication,
                "pdf_type": sample.pdf_type,
                "sha256": sample.sha256,
                "has_reference_transcription": has_ref,
                "inspection": {
                    "verdict": inspection.verdict.value,
                    "use_embedded_text": inspection.use_embedded_text,
                    "reason": inspection.reason,
                    "char_count": inspection.char_count,
                    "meaningful_word_count": inspection.meaningful_word_count,
                    "devanagari_ratio": inspection.devanagari_ratio,
                    "latin_ratio": inspection.latin_ratio,
                    "corrupted_symbol_ratio": inspection.corrupted_symbol_ratio,
                    "spatial_text_coverage": inspection.spatial_text_coverage,
                    "image_coverage": inspection.image_coverage,
                    "inspection_ms": inspection.inspection_ms,
                },
                "rendered_original": {
                    "image_path": str(rendered.image_path),
                    "dpi": rendered.dpi,
                    "width_px": rendered.width_px,
                    "height_px": rendered.height_px,
                    "file_size_bytes": rendered.file_size_bytes,
                    "render_ms": rendered.render_ms,
                },
                "text_layer_accuracy": text_layer_eval,
                "variant_runs": variant_runs,
            }
        )

    status = "COMPLETE" if not blocked_reasons else "BLOCKED"
    return {
        "benchmark_status": status,
        "dataset_name": manifest.dataset_name,
        "authorization_owner": manifest.authorization_owner,
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
        },
        "normalization_rules": asdict(norm_rules),
        "engine_availability": {e.engine_name: e.check_availability() for e in engines},
        "blocked_reasons": blocked_reasons,
        "samples": sample_reports,
    }


OptionalDict = Dict[str, Any] | None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Project EUREKA Phase 1 Newspaper OCR Benchmark")
    parser.add_argument("--manifest", type=Path, required=True, help="Path to authorized dataset manifest.json")
    parser.add_argument("--work-dir", type=Path, required=True, help="Untracked directory for rendered images/outputs")
    parser.add_argument("--report-out", type=Path, required=True, help="Output JSON report path")
    args = parser.parse_args(argv)

    try:
        manifest = load_and_validate_manifest(args.manifest, verify_files_exist=True, verify_hashes=True)
    except ManifestValidationError as exc:
        print(f"[BLOCKED] Manifest validation failed: {exc}", file=sys.stderr)
        return 2

    engines: List[BaseOCREngine] = [TesseractOCREngine(), PaddleOCREngine()]
    report = run_benchmark_on_manifest(manifest, work_dir=args.work_dir, engines=engines)
    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    args.report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Benchmark finished with status={report['benchmark_status']}. Report: {args.report_out}")
    return 0 if report["benchmark_status"] == "COMPLETE" else 3


if __name__ == "__main__":
    raise SystemExit(main())
