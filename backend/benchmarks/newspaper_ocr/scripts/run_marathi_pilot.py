"""Marathi 4-publication pilot & full-edition evaluation workflow (reusing Phase 1 harness).

Planned Dataset Scope (Section 7):
- Publications: Loksatta, Marathi Lokmat, Sakal, Maharashtra Times (~12 pilot pages; ~3 per publication),
  followed by full-edition processing and separate controlled 2x workload replay accounting.
- Separates native PDF_TEXT accuracy from OCR accuracy and refuses to compute accuracy without
  authorized Marathi PDFs and human-verified ground truth transcriptions.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..evaluation.manifest import DatasetManifest, load_and_validate_manifest
from ..evaluation.metrics import compute_cer, compute_wer
from ..evaluation.normalization import NormalizationRuleSet, normalize_nfc

EXPECTED_MARATHI_PUBLICATIONS = ("loksatta", "lokmat_marathi", "sakal", "maharashtra_times")
STANDARD_TIER_USD_PER_1K_PAGES = 1.50  # Google Document AI Enterprise Document OCR (>1,000 free pages/month)
HIGH_VOLUME_USD_PER_1K_PAGES = 0.60   # >5,000,000 pages/month tier


def estimate_document_ai_cost_usd(total_pages: int, *, include_free_tier: bool = True) -> float:
    """Estimate Document AI Enterprise Document OCR billable cost from verified monthly tier rates."""
    if total_pages <= 0:
        return 0.0
    billable = max(0, total_pages - 1000) if include_free_tier else total_pages
    if billable <= 5_000_000:
        return round((billable / 1000.0) * STANDARD_TIER_USD_PER_1K_PAGES, 4)
    first_tier = (5_000_000 / 1000.0) * STANDARD_TIER_USD_PER_1K_PAGES
    overflow = ((billable - 5_000_000) / 1000.0) * HIGH_VOLUME_USD_PER_1K_PAGES
    return round(first_tier + overflow, 4)


def evaluate_marathi_pilot_readiness(manifest: DatasetManifest) -> Dict[str, Any]:
    """Validate whether an authorized 4-publication Marathi pilot & ground-truth dataset is ready."""
    pubs_present = {s.publication.strip().lower().replace(" ", "_"): 0 for s in manifest.samples}
    verified_refs = 0
    blocked_reasons: List[str] = []

    for s in manifest.samples:
        norm_pub = s.publication.strip().lower().replace(" ", "_")
        pubs_present[norm_pub] = pubs_present.get(norm_pub, 0) + 1
        if "lokmat_samachar" in norm_pub or "hindi" in norm_pub:
            blocked_reasons.append(
                f"{s.sample_id}: '{s.publication}' is Hindi/Devanagari layout data only and cannot establish Marathi accuracy."
            )
        if s.has_reference_transcription():
            verified_refs += 1
        else:
            blocked_reasons.append(f"{s.sample_id}: missing manually verified ground-truth transcription.")

    for pub in EXPECTED_MARATHI_PUBLICATIONS:
        if pub not in pubs_present:
            blocked_reasons.append(f"Missing authorized Marathi edition samples for '{pub}'.")

    total_pages = len(manifest.samples)
    status = "READY" if not blocked_reasons else "BLOCKED"
    return {
        "dataset_name": manifest.dataset_name,
        "status": status,
        "total_samples": total_pages,
        "verified_references": verified_refs,
        "publications_counts": pubs_present,
        "expected_publications": list(EXPECTED_MARATHI_PUBLICATIONS),
        "estimated_docai_pilot_cost_usd_no_free_tier": estimate_document_ai_cost_usd(total_pages, include_free_tier=False),
        "blocked_reasons": blocked_reasons,
    }


def score_extraction_vs_ocr(
    *,
    reference_text: str,
    extracted_text: Optional[str],
    extraction_method: str,
    rules: NormalizationRuleSet = NormalizationRuleSet(),
) -> Dict[str, Any]:
    """Compute CER/WER transparently while preserving PDF_TEXT vs OCR separation."""
    ref = normalize_nfc(reference_text)
    if not ref.strip():
        raise ValueError("Verified ground-truth reference_text cannot be empty.")
    hyp = normalize_nfc(extracted_text or "")
    cer = compute_cer(ref, hyp, rules=rules)
    wer = compute_wer(ref, hyp, rules=rules)
    return {
        "extraction_method": extraction_method,
        "cer": asdict(cer),
        "wer": asdict(wer),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate or score the 4-publication Marathi OCR pilot manifest.")
    parser.add_argument("--manifest", type=Path, help="Path to authorized Marathi dataset manifest JSON.")
    parser.add_argument("--out-json", type=Path, help="Optional JSON report path outside Git.")
    args = parser.parse_args(argv)

    if args.manifest is None:
        report = {
            "status": "BLOCKED",
            "reason": "No authorized Marathi 4-publication dataset manifest supplied (Loksatta, Marathi Lokmat, Sakal, Maharashtra Times).",
            "expected_publications": list(EXPECTED_MARATHI_PUBLICATIONS),
        }
        print(json.dumps(report, indent=2))
        return 2

    manifest = load_and_validate_manifest(args.manifest, verify_files_exist=True, verify_hashes=True)
    report = evaluate_marathi_pilot_readiness(manifest)
    payload = json.dumps(report, indent=2)
    if args.out_json:
        args.out_json.write_text(payload, encoding="utf-8")
    print(payload)
    return 0 if report["status"] == "READY" else 2


if __name__ == "__main__":
    sys.exit(main())
