"""Focused Level 1/2 tests for lightweight column-aware layout grouping & Phase 4C.7 exports."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from newspaper_ocr.evaluation.column_reading_order import (
    compare_fullpage_reading_order,
    compare_tiled_reading_order,
    reconstruct_column_aware_reading_order,
    stitch_tiled_ocr_regions,
)
from newspaper_ocr.evaluation.reading_order import (
    DetectedRegion,
    extract_regions_from_paddle_result,
)

LOCAL_APP = Path(os.environ.get("LOCALAPPDATA", ""))
CATALOG_DIR = Path(os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (LOCAL_APP / "EUREKA_DATASET_CATALOG"))
FULLPAGE_RESULTS_DIR = CATALOG_DIR / "phase4c7_fullpage" / "kaggle_export" / "eureka_fullpage_results"
TRUNCATION_EXP_DIR = (
    CATALOG_DIR
    / "phase4c7_fullpage"
    / "kaggle_export"
    / "eureka_4c7_truncation_exp"
    / "eureka_4c7_truncation_exp"
)
STAGE2_RESULTS_JSON = (
    CATALOG_DIR / "kaggle_stage2_results" / "eureka_results" / "all_passages_exploratory_results.json"
)


def test_extract_regions_handles_multi_element_and_bare_dict_and_v2_payloads() -> None:
    multi = {
        "passage_id": "multi_tile",
        "raw_structured_output": [
            {"res": {"rec_texts": ["भाग एक"], "rec_scores": [0.95], "rec_boxes": [[10, 10, 100, 50]]}},
            {"res": {"rec_texts": ["भाग दोन"], "rec_scores": [0.96], "rec_boxes": [[10, 70, 110, 110]]}},
        ],
    }
    regs_multi = extract_regions_from_paddle_result(multi)
    assert [r.text for r in regs_multi] == ["भाग एक", "भाग दोन"]
    assert [r.orig_index for r in regs_multi] == [0, 1]

    bare = {
        "passage_id": "bare_dict",
        "raw_structured_output": {"res": {"rec_texts": ["एकटा"], "rec_scores": [0.99], "rec_boxes": [[0, 0, 50, 40]]}},
    }
    assert [r.text for r in extract_regions_from_paddle_result(bare)] == ["एकटा"]

    v2 = {
        "passage_id": "v2_nested",
        "raw_structured_output": [[[[[20, 10], [120, 10], [120, 50], [20, 50]], ("जुना फॉरमॅट", 0.92)]]],
    }
    assert [r.text for r in extract_regions_from_paddle_result(v2)] == ["जुना फॉरमॅट"]


def test_column_aware_separates_masthead_spanning_headline_inset_and_multi_columns() -> None:
    regions = [
        DetectedRegion(0, "दैनिक", 1200, 20, 1900, 170, 0.99),
        DetectedRegion(1, "मराठी", 1950, 25, 2800, 175, 0.99),
        DetectedRegion(2, "महामुंबई", 120, 265, 850, 380, 0.99),
        DetectedRegion(3, "मोठी बातमी", 880, 260, 1780, 385, 0.99),
        DetectedRegion(4, "पहिली ओळ", 450, 405, 870, 470, 0.99),
        DetectedRegion(5, "डावा भाग", 110, 420, 430, 475, 0.99),
        DetectedRegion(6, "दुसरी ओळ", 110, 490, 870, 550, 0.99),
        DetectedRegion(7, "तिसरी ओळ", 110, 1100, 870, 1160, 0.99),
        DetectedRegion(8, "कॉलम दोन", 970, 405, 1770, 470, 0.99),
        DetectedRegion(9, "पुढील मजकूर", 970, 490, 1770, 550, 0.99),
        DetectedRegion(10, "शेवटची ओळ", 970, 1100, 1770, 1160, 0.99),
        DetectedRegion(11, "महत्त्वाची टीप", 400, 720, 1500, 800, 0.99),
        DetectedRegion(12, "तपशील माहिती", 400, 810, 1500, 870, 0.99),
        DetectedRegion(13, "उजवा स्तंभ", 1920, 265, 2680, 340, 0.99),
        DetectedRegion(14, "बातमी तीन", 1920, 360, 2680, 420, 0.99),
        DetectedRegion(15, "सविस्तर वृत्त", 1920, 750, 2680, 810, 0.99),
        DetectedRegion(16, "शेवट", 1920, 1100, 2680, 1160, 0.99),
    ]
    comp = reconstruct_column_aware_reading_order(regions, page_width_px=2800.0)

    # All three representations are strictly preserved separately
    assert comp.original_text
    assert comp.single_column_text != comp.column_aware_text
    assert sorted(comp.reordered_indices) == list(range(17))
    assert comp.fallback_zone_count == 0
    assert len(comp.zones) >= 5

    # Right sidebar should stay distinct from left two-column block; spanning headline precedes left columns
    col_text = comp.column_aware_text
    assert "दैनिक मराठी" in col_text
    assert "महामुंबई मोठी बातमी" in col_text
    assert col_text.index("महामुंबई मोठी बातमी") < col_text.index("डावा भाग पहिली ओळ") < col_text.index("कॉलम दोन")
    assert col_text.index("कॉलम दोन") < col_text.index("उजवा स्तंभ")


def test_column_aware_does_not_split_narrow_justified_single_column() -> None:
    regions = [
        DetectedRegion(0, "टॅक्सी प्रकल्पाला", 894, 3212, 1259, 3290, 0.99),
        DetectedRegion(1, "जबाबदार धरणे योग्य", 1270, 3209, 1729, 3285, 0.99),
        DetectedRegion(2, "नाही. त्यामुळे", 894, 3310, 1259, 3387, 0.99),
        DetectedRegion(3, "संबंधितांनी काम", 1270, 3305, 1729, 3367, 0.99),
    ]
    comp = reconstruct_column_aware_reading_order(regions, page_width_px=6250.0)
    assert len(comp.zones) == 1
    assert comp.column_aware_text == "टॅक्सी प्रकल्पाला जबाबदार धरणे योग्य\nनाही. त्यामुळे संबंधितांनी काम"


def test_stitch_tiled_ocr_regions_prefers_interior_box_over_clipped_boundary_fragment() -> None:
    tiled = {
        "orig_width_px": 6250,
        "orig_height_px": 10035,
        "tiles": [
            {
                "tile_id": "r1_c0",
                "crop_box_xyxy": [0, 3264, 3264, 6784],
                "raw_structured_output": [
                    {"res": {"rec_texts": ["A Re"], "rec_scores": [0.91], "rec_boxes": [[3141, 1311, 3264, 1363]]}}
                ],
            },
            {
                "tile_id": "r1_c1",
                "crop_box_xyxy": [2986, 3264, 6250, 6784],
                "raw_structured_output": [
                    {
                        "res": {
                            "rec_texts": ["A", "Reputed"],
                            "rec_scores": [0.99, 0.98],
                            "rec_boxes": [[161, 1317, 197, 1358], [212, 1313, 424, 1366]],
                        }
                    }
                ],
            },
        ],
    }
    dedup_regions, stats = stitch_tiled_ocr_regions(tiled)
    assert stats.raw_non_empty_regions == 3
    assert stats.deduplicated_regions == 2
    assert stats.removed_overlap_duplicates == 1
    assert [r.text for r in dedup_regions] == ["A", "Reputed"]


@pytest.mark.skipif(not STAGE2_RESULTS_JSON.is_file(), reason="Stage 2 results JSON not present.")
def test_column_aware_separates_panvel_municipal_table_while_preserving_1col_prose() -> None:
    passages = json.loads(STAGE2_RESULTS_JSON.read_text(encoding="utf-8"))["passages"]
    diff_count = 0
    for p in passages:
        comp = compare_fullpage_reading_order(p)
        assert comp.region_count >= 1
        if comp.order_changed_vs_single_col:
            diff_count += 1
        if p["passage_id"] == "loksatta_20261213_p011_pass02":
            # 3-column Panvel table separates at least Col 3 right block from Col 1/2
            assert len(comp.zones) >= 2
            assert comp.order_changed_vs_single_col is True
    assert diff_count <= 2


@pytest.mark.skipif(not FULLPAGE_RESULTS_DIR.is_dir(), reason="Phase 4C.7 Kaggle full-page export not present.")
def test_phase4c7_fullpage_exports_contracts_and_column_aware_separation() -> None:
    summary = json.loads((FULLPAGE_RESULTS_DIR / "summary.json").read_text(encoding="utf-8"))
    assert summary["pages_completed"] == 3
    assert summary["accuracy_status"].startswith("ACCURACY BLOCKED")
    assert summary["setup"]["warmup_excluded_from_scored_inference"] is True

    for page_fn in ("lokmat_20261213_p001.json", "mt_20261213_p015_printed14.json", "loksatta_20261213_p010.json"):
        data = json.loads((FULLPAGE_RESULTS_DIR / "pages" / page_fn).read_text(encoding="utf-8"))
        comp = compare_fullpage_reading_order(data)
        assert comp.region_count > 400
        assert comp.order_changed_vs_raw is True
        assert comp.order_changed_vs_single_col is True
        assert len(comp.zones) >= 10
        assert comp.original_text != comp.column_aware_text

    tiled = json.loads(
        (FULLPAGE_RESULTS_DIR / "bounded_comparison" / "loksatta_20261213_p010_tiled300dpi.json").read_text(
            encoding="utf-8"
        )
    )
    comp_tiled, stats = compare_tiled_reading_order(tiled)
    assert stats.deduplicated_regions > 2000
    assert stats.removed_overlap_duplicates > 100
    assert comp_tiled.region_count == stats.deduplicated_regions
    assert len(comp_tiled.zones) >= 10


def test_stitch_tiled_ocr_regions_suppresses_clipped_horizontal_row_seam_slivers() -> None:
    tiled = {
        "orig_w": 6250,
        "orig_h": 6784,
        "tiles": [
            {
                "label": "r0_c0",
                "crop_box_xyxy": [0, 0, 3264, 3520],
                "raw_structured_output": [
                    {
                        "res": {
                            "rec_texts": ["टॅक्सी", "प्रकल्पाला", "जबाबदार", "धरणे", "योग्य", "ठरते"],
                            "rec_scores": [0.92, 0.91, 0.92, 0.99, 0.99, 0.97],
                            "rec_boxes": [
                                [894, 3212, 1031, 3290],
                                [1033, 3226, 1259, 3290],
                                [1270, 3234, 1477, 3286],
                                [1484, 3218, 1606, 3288],
                                [1602, 3209, 1729, 3298],
                                [895, 3295, 1050, 3373],
                            ],
                        }
                    }
                ],
            },
            {
                "label": "r1_c0",
                "crop_box_xyxy": [0, 3264, 3264, 6784],
                "raw_structured_output": [
                    {
                        "res": {
                            # Top-edge clipped multi-word sliver spanning the 5 unclipped words in r0_c0,
                            # plus a duplicate interior line and a unique line below the overlap band.
                            "rec_texts": ["चरसा्रयएपाराजजाजदार चरणचाँय", "ठरते", "नवीन ओळ"],
                            "rec_scores": [0.64, 0.96, 0.98],
                            "rec_boxes": [
                                [934, 0, 1720, 23],
                                [895, 31, 1050, 109],
                                [895, 300, 1150, 375],
                            ],
                        }
                    }
                ],
            },
        ],
    }
    dedup_regions, stats = stitch_tiled_ocr_regions(tiled)
    assert stats.raw_non_empty_regions == 9
    assert stats.deduplicated_regions == 7
    assert stats.removed_overlap_duplicates == 2
    assert stats.seam_clipped_suppressed == 1
    assert [r.text for r in dedup_regions] == ["टॅक्सी", "प्रकल्पाला", "जबाबदार", "धरणे", "योग्य", "ठरते", "नवीन ओळ"]


@pytest.mark.skipif(not TRUNCATION_EXP_DIR.is_dir(), reason="Phase 4C.7 truncation experiment export not present.")
def test_phase4c7_truncation_exp_contracts_and_seam_cleanup() -> None:
    ab = json.loads((TRUNCATION_EXP_DIR / "r1_c1_controlled_ab.json").read_text(encoding="utf-8"))
    assert ab["baseline"]["max_candidates"] == 1000
    assert ab["treatment"]["max_candidates"] == 10000
    assert ab["baseline"]["dt_polys_count"] == 491
    assert ab["treatment"]["dt_polys_count"] == 625
    assert ab["baseline"]["min_y1_rec"] == 795
    assert ab["treatment"]["min_y1_rec"] == 0

    loks_tiled = json.loads((TRUNCATION_EXP_DIR / "loksatta_20261213_p010_tiled300dpi_mc10000.json").read_text(encoding="utf-8"))
    comp_loks, stats_loks = compare_tiled_reading_order(loks_tiled)
    assert stats_loks.raw_non_empty_regions == 2902
    assert stats_loks.deduplicated_regions == 2612
    assert stats_loks.seam_clipped_suppressed == 161
    assert comp_loks.fallback_zone_count == 0
    assert "चरसा्रयएपाराजजाजदार" not in comp_loks.column_aware_text
    assert comp_loks.original_text != comp_loks.single_column_text
    assert comp_loks.single_column_text != comp_loks.column_aware_text

    lokm_sp = json.loads((TRUNCATION_EXP_DIR / "lokmat_20261213_p001_singlepass_mc10000.json").read_text(encoding="utf-8"))
    comp_lokm_sp = compare_fullpage_reading_order(lokm_sp)
    assert comp_lokm_sp.region_count == 623
    assert comp_lokm_sp.fallback_zone_count == 0
    assert "विषारी" in comp_lokm_sp.column_aware_text

    lokm_tiled = json.loads((TRUNCATION_EXP_DIR / "lokmat_20261213_p001_tiled1x2_mc10000.json").read_text(encoding="utf-8"))
    comp_lokm_tiled, stats_lokm = compare_tiled_reading_order(lokm_tiled)
    assert stats_lokm.raw_non_empty_regions == 1327
    assert stats_lokm.deduplicated_regions == 1130
    assert comp_lokm_tiled.fallback_zone_count == 0

    mt_ctrl = json.loads((TRUNCATION_EXP_DIR / "mt_20261213_p015_printed14_singlepass_mc10000.json").read_text(encoding="utf-8"))
    comp_mt = compare_fullpage_reading_order(mt_ctrl)
    assert mt_ctrl["dt_polys_count"] == 560
    assert comp_mt.region_count == 554
    assert comp_mt.fallback_zone_count == 0
