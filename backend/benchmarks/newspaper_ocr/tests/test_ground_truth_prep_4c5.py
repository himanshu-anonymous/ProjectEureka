"""Focused Phase 4C.5 tests for passage-level GT preparation, crops, normalization & metrics."""

from __future__ import annotations

import csv
import json
import os
import unicodedata
from pathlib import Path

import pytest
from PIL import Image

from newspaper_ocr.evaluation.manifest import compute_file_sha256
from newspaper_ocr.evaluation.metrics import compute_cer, compute_wer
from newspaper_ocr.evaluation.normalization import NormalizationRuleSet, normalize_for_evaluation, normalize_nfc

ALLOWED_VERIFICATION_STATUSES = {
    "PENDING_TRANSCRIPTION",
    "TRANSCRIBED",
    "PENDING_REVIEW",
    "VERIFIED",
    "REJECTED",
}

LIVE_PILOT_DIR = (
    Path(os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (Path(os.environ.get("LOCALAPPDATA", "")) / "EUREKA_DATASET_CATALOG"))
    / "benchmark_pilot"
)


def test_deterministic_scoring_normalization_preserves_devanagari_punctuation_numerals_mixed() -> None:
    rules = NormalizationRuleSet(unicode_form="NFC", collapse_whitespace=True, strip_zero_width=True, normalize_punctuation_spacing=False)
    # Decomposed NFD nukta + linebreaks + extra spaces + mixed Marathi/English/Devanagari numerals & punctuation
    nfd_sample = unicodedata.normalize("NFD", "छत्रपती संभाजीनगर :   १३ डिसेंबर २०२६ रोजी\n\n'Foreign Advisory Board' मध्ये निवड!")
    nfc_raw = normalize_nfc(nfd_sample)
    norm_eval = normalize_for_evaluation(nfd_sample, rules=rules)

    assert unicodedata.is_normalized("NFC", nfc_raw)
    assert unicodedata.is_normalized("NFC", norm_eval)
    assert "\n" not in norm_eval
    assert "  " not in norm_eval
    assert "१३ डिसेंबर २०२६" in norm_eval
    assert "Foreign Advisory Board" in norm_eval
    assert ":" in norm_eval and "!" in norm_eval


def test_synthetic_marathi_cer_wer_metric_sanity() -> None:
    rules = NormalizationRuleSet()
    ref = "मुंबई : महापालिकेने ५ कोटी रुपये थकबाकी वसुलीसाठी नोटीस दिली."
    # Exact match -> 0.0 error
    assert compute_cer(ref, ref, rules=rules).error_rate == 0.0
    assert compute_wer(ref, ref, rules=rules).error_rate == 0.0

    # Inject a genuine matra/numeral substitution -> bounded non-zero CER & WER
    hyp = "मुंबई : महापालिकेने ६ कोटी रुपये थकबाकी वसुलीसाठी नोटीस दिली."
    cer = compute_cer(ref, hyp, rules=rules)
    wer = compute_wer(ref, hyp, rules=rules)
    assert cer.substitutions == 1 and cer.deletions == 0 and cer.insertions == 0
    assert 0.0 < cer.error_rate < 0.05
    assert wer.substitutions == 1 and wer.error_rate == pytest.approx(1.0 / len(ref.split()))


@pytest.mark.skipif(not LIVE_PILOT_DIR.is_dir(), reason="Live EUREKA_DATASET_CATALOG/benchmark_pilot directory not present.")
def test_live_24_passage_crops_schema_hashes_and_blocked_state() -> None:
    gt_ref_dir = LIVE_PILOT_DIR / "ground_truth_references"
    crop_manifest_path = gt_ref_dir / "passage_crop_manifest.json"
    progress_csv = gt_ref_dir / "ground_truth_progress.csv"
    review_md = gt_ref_dir / "ground_truth_review_report.md"
    input_manifest = json.loads((LIVE_PILOT_DIR / "benchmark_input_manifest.json").read_text(encoding="utf-8"))

    assert crop_manifest_path.is_file()
    assert progress_csv.is_file()
    assert review_md.is_file()

    # Readiness must stay explicitly BLOCKED until independent human verification occurs
    p4c5 = input_manifest["phase4c5_passage_ground_truth"]
    assert p4c5["status"] == "BLOCKED"
    assert p4c5["total_passages"] == 24
    assert p4c5["verified_passages"] == 0

    crop_manifest = json.loads(crop_manifest_path.read_text(encoding="utf-8"))
    assert crop_manifest["total_passages"] == 24
    assert crop_manifest["verified_count"] == 0
    assert crop_manifest["status"] == "BLOCKED"

    page_counts: dict[str, int] = {}
    for entry in crop_manifest["passages"]:
        sid = entry["sample_id"]
        page_counts[sid] = page_counts.get(sid, 0) + 1

        assert entry["verification_status"] == "PENDING_TRANSCRIPTION"
        assert set(entry["allowed_statuses"]) == ALLOWED_VERIFICATION_STATUSES
        assert entry["raw_transcription"] == ""
        assert entry["normalized_scoring_text"] == ""
        assert entry["transcriber_id"] is None and entry["reviewer_id"] is None

        src_p = Path(entry["source_image_path"])
        crop_p = Path(entry["crop_image_path"])
        assert src_p.is_file() and crop_p.is_file()
        assert compute_file_sha256(src_p) == entry["source_image_sha256"]
        assert compute_file_sha256(crop_p) == entry["crop_image_sha256"]

        with Image.open(src_p) as src_im, Image.open(crop_p) as crop_im:
            sw, sh = src_im.size
            x0, y0, x1, y1 = entry["crop_box_px_300dpi"]
            assert 0 <= x0 < x1 <= sw
            assert 0 <= y0 < y1 <= sh
            assert crop_im.mode == "RGB"
            assert crop_im.size == (x1 - x0, y1 - y0)
            assert crop_im.size == (entry["crop_width_px"], entry["crop_height_px"])

    assert len(page_counts) == 12 and all(cnt == 2 for cnt in page_counts.values())

    with open(progress_csv, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 24
    assert all(r["verification_status"] == "PENDING_TRANSCRIPTION" for r in rows)
