"""Focused Level 1/2 tests for experimental reading-order reconstruction and Kaggle Stage 2 export contracts."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from pathlib import Path

import pytest

from newspaper_ocr.evaluation.reading_order import (
    DetectedRegion,
    compare_passage_reading_order,
    extract_regions_from_paddle_result,
    reconstruct_single_column_reading_order,
)

LOCAL_APP = Path(os.environ.get("LOCALAPPDATA", ""))
CATALOG_DIR = Path(os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (LOCAL_APP / "EUREKA_DATASET_CATALOG"))
STAGE2_EXPORT_ZIP = CATALOG_DIR / "kaggle_stage2_results" / "eureka_ppocrv5_gpu_results.zip"
STAGE2_RESULTS_DIR = CATALOG_DIR / "kaggle_stage2_results" / "eureka_results"
PILOT_MANIFEST_JSON = CATALOG_DIR / "benchmark_pilot" / "ground_truth_references" / "passage_crop_manifest.json"


def test_reconstruct_single_column_fixes_tall_300dpi_matra_top_y_inversions() -> None:
    # Simulates Loksatta ~78px tall 300 DPI Devanagari boxes where upper vowel signs shift y1 > 10px,
    # causing PaddleOCR's fixed-pixel sorted_boxes rule to emit right-side words before left-side words.
    regions = [
        DetectedRegion(orig_index=0, text="सखोल", x1=398, y1=414, x2=566, y2=492, confidence=0.999),
        DetectedRegion(orig_index=1, text="चौकशी", x1=553, y1=408, x2=729, y2=493, confidence=0.999),
        DetectedRegion(orig_index=2, text="सरकार", x1=130, y1=428, x2=292, y2=490, confidence=0.998),
        DetectedRegion(orig_index=3, text="याची", x1=284, y1=414, x2=408, y2=495, confidence=0.986),
        DetectedRegion(orig_index=4, text="राज्य", x1=26, y1=436, x2=135, y2=488, confidence=0.921),
    ]
    comp = reconstruct_single_column_reading_order(regions)

    # Original emission order must remain strictly preserved separately
    assert comp.original_lines == ("सखोल", "चौकशी", "सरकार", "याची", "राज्य")
    assert comp.order_changed is True
    assert comp.grouped_line_count == 1
    assert comp.reconstructed_text == "राज्य सरकार याची सखोल चौकशी"
    assert "multi-column" in comp.scope_warning.lower()


def test_reconstruct_single_column_preserves_multiline_tb_and_lr_and_handles_empty_boxes() -> None:
    regions = [
        DetectedRegion(orig_index=0, text="", x1=10, y1=10, x2=20, y2=20, confidence=0.0),
        DetectedRegion(orig_index=1, text="दु.४", x1=262, y1=109, x2=423, y2=258, confidence=0.81),
        DetectedRegion(orig_index=2, text="मंदिर", x1=707, y1=94, x2=879, y2=236, confidence=0.98),
        DetectedRegion(orig_index=3, text="आज", x1=47, y1=91, x2=282, y2=269, confidence=0.99),
        DetectedRegion(orig_index=4, text="ठाणे", x1=500, y1=320, x2=620, y2=385, confidence=0.97),
        DetectedRegion(orig_index=5, text="गडकरी", x1=120, y1=315, x2=340, y2=390, confidence=0.96),
    ]
    comp = reconstruct_single_column_reading_order(regions)

    assert comp.region_count == 5
    assert comp.grouped_line_count == 2
    assert comp.reconstructed_text == "आज दु.४ मंदिर\nगडकरी ठाणे"
    assert comp.grouped_lines[0].y_center < comp.grouped_lines[1].y_center


def test_extract_regions_supports_dt_polys_fallback() -> None:
    record = {
        "passage_id": "synthetic_poly",
        "raw_structured_output": [
            {
                "res": {
                    "rec_texts": ["उजवीकडे", "डावीकडे"],
                    "rec_scores": [0.95, 0.96],
                    "dt_polys": [
                        [[300, 10], [420, 12], [420, 75], [300, 73]],
                        [[20, 22], [180, 20], [180, 78], [20, 80]],
                    ],
                }
            }
        ],
    }
    regions = extract_regions_from_paddle_result(record)
    assert len(regions) == 2
    comp = reconstruct_single_column_reading_order(regions)
    assert comp.reconstructed_text == "डावीकडे उजवीकडे"


@pytest.mark.skipif(not STAGE2_EXPORT_ZIP.is_file(), reason="Downloaded Stage 2 Kaggle export ZIP not present.")
def test_stage2_exported_zip_contracts_hashes_provenance_and_real_reading_order() -> None:
    manifest = json.loads(PILOT_MANIFEST_JSON.read_text(encoding="utf-8"))
    expected_sha = {p["passage_id"]: p["crop_image_sha256"] for p in manifest["passages"]}
    assert len(expected_sha) == 24

    with zipfile.ZipFile(STAGE2_EXPORT_ZIP, "r") as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert "eureka_results/all_passages_exploratory_results.json" in names
        assert "eureka_results/stage1_gate_report.json" in names
        assert "eureka_results/gpu_environment_report.json" in names
        assert "eureka_results/checkpoint_manifest.json" in names
        assert "eureka_results/error_log.jsonl" in names

    summary = json.loads((STAGE2_RESULTS_DIR / "all_passages_exploratory_results.json").read_text(encoding="utf-8"))
    assert summary["completed_crops"] == 24
    assert summary["failed_crops"] == 0
    assert summary["timings_ms"]["warmup_ms"] > 0
    assert summary["timings_ms"]["model_init_ms"] > 0

    passages = summary["passages"]
    assert len(passages) == 24
    seen_ids = {p["passage_id"] for p in passages}
    assert seen_ids == set(expected_sha.keys())
    assert sum(1 for p in passages if p["stage"] == "stage1_gate") == 3
    assert sum(1 for p in passages if p["stage"] == "stage2_batch") == 21

    for p in passages:
        pid = p["passage_id"]
        assert p["crop_image_sha256"] == expected_sha[pid]
        crop_path = Path(os.path.expandvars(r"%LOCALAPPDATA%\EUREKA_DATASET_CATALOG\benchmark_pilot")) / "assets" / "passage_crops" / f"{pid}_300dpi.png"
        assert hashlib.sha256(crop_path.read_bytes()).hexdigest() == expected_sha[pid]

        comp = compare_passage_reading_order(p)
        # Original text inside exported JSON remains completely untouched
        assert p["raw_ocr_text"]
        assert comp.grouped_line_count >= 1
        if pid == "loksatta_20261213_p001_pass01":
            assert comp.order_changed is True
            assert "राज्य सरकार याची सखोल चौकशी" in comp.reconstructed_text
            assert "करणार आहे, असे मुख्यमंत्री" in comp.reconstructed_text
        if pid == "mt_20261213_p012_pass02":
            assert comp.order_changed is True
            assert "आज दु.४ श्री शिवाजी मंदिर दादर" in comp.reconstructed_text
