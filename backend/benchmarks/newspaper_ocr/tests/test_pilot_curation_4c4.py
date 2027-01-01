"""Focused Phase 4C.4 tests for 12-page Marathi benchmark sample curation & GT preparation."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from pathlib import Path

import pytest
from PIL import Image

from newspaper_ocr.evaluation.manifest import compute_file_sha256, load_and_validate_manifest
from newspaper_ocr.scripts.run_marathi_pilot import evaluate_marathi_pilot_readiness

REQUIRED_CSV_COLUMNS = [
    "publication",
    "document_id",
    "edition_date",
    "regional_edition",
    "pdf_page_number",
    "printed_page_number",
    "page_category",
    "selection_rationale",
    "original_relative_path",
    "source_asset_status",
    "rendered_image_path",
    "ground_truth_status",
]

ALLOWED_ELIGIBLE_RANGES = {
    "lokmat_marathi": set(range(1, 13)),
    "loksatta": set(range(1, 16)) | {18},
    "maharashtra_times": set(range(3, 10)) | set(range(11, 20)),
}

LIVE_CATALOG_DIR = Path(os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (Path(os.environ.get("LOCALAPPDATA", "")) / "EUREKA_DATASET_CATALOG"))
LIVE_PILOT_DIR = LIVE_CATALOG_DIR / "benchmark_pilot"


def _validate_gt_template_dict(data: dict, expected_sample_id: str) -> None:
    assert data["sample_id"] == expected_sample_id
    assert data["ground_truth_status"] in ("PENDING_HUMAN_TRANSCRIPTION", "PENDING_TRANSCRIPTION")
    assert data["unicode_normalization"] == "NFC"
    assert data["full_page_transcription_nfc"] is None
    assert data["transcriber_id"] is None
    assert data["verifier_id"] is None
    assert data["canonical_image"]["dpi"] == 300
    assert data["canonical_image"]["color_mode"] == "RGB"
    assert data["canonical_image"]["preprocessing"] == "none"

    w_px = data["canonical_image"]["width_px"]
    h_px = data["canonical_image"]["height_px"]
    assert isinstance(data["passages"], list) and len(data["passages"]) >= 2
    for p in data["passages"]:
        assert p.get("human_transcription_nfc") is None and (p.get("raw_transcription") in (None, ""))
        xn0, yn0, xn1, yn1 = p["box_norm"]
        assert 0.0 <= xn0 < xn1 <= 1.0
        assert 0.0 <= yn0 < yn1 <= 1.0
        xp0, yp0, xp1, yp1 = p["box_px_300dpi"]
        assert 0 <= xp0 < xp1 <= w_px
        assert 0 <= yp0 < yp1 <= h_px


def test_synthetic_12page_manifest_gt_schema_and_blocked_readiness(tmp_path: Path) -> None:
    pdf_files = {}
    img_files = {}
    samples = []
    csv_rows = []

    categories = [
        "standard_news_image_text",
        "dense_multicolumn_marathi",
        "small_font_dense_editorial",
        "complex_mixed_table_typography",
    ]
    pub_pages = {
        "lokmat_marathi": [1, 2, 8, 9],
        "loksatta": [1, 6, 10, 11],
        "maharashtra_times": [3, 4, 12, 15],
    }

    for pub, pnos in pub_pages.items():
        pdf_p = tmp_path / f"{pub}_2026-12-13.pdf"
        img_pdf = Image.new("RGB", (600, 900), color=(255, 255, 255))
        img_pdf.save(str(pdf_p), "PDF", resolution=72.0)
        img_pdf.close()
        pdf_files[pub] = (pdf_p, compute_file_sha256(pdf_p))

        for idx, pno in enumerate(pnos):
            sid = f"{pub}_p{pno:03d}"
            png_p = tmp_path / "pages" / f"{sid}.png"
            png_p.parent.mkdir(parents=True, exist_ok=True)
            im = Image.new("RGB", (2500, 3750), color=(250, 250, 250))
            im.save(str(png_p), "PNG")
            im.close()
            img_files[sid] = (png_p, compute_file_sha256(png_p))

            tpl = {
                "sample_id": sid,
                "ground_truth_status": "PENDING_HUMAN_TRANSCRIPTION",
                "unicode_normalization": "NFC",
                "full_page_transcription_nfc": None,
                "transcriber_id": None,
                "verifier_id": None,
                "canonical_image": {"dpi": 300, "width_px": 2500, "height_px": 3750, "color_mode": "RGB", "preprocessing": "none"},
                "passages": [
                    {"passage_id": f"{sid}_b1", "box_norm": [0.05, 0.1, 0.5, 0.4], "box_px_300dpi": [125, 375, 1250, 1500], "human_transcription_nfc": None},
                    {"passage_id": f"{sid}_b2", "box_norm": [0.52, 0.1, 0.95, 0.4], "box_px_300dpi": [1300, 375, 2375, 1500], "human_transcription_nfc": None},
                    {"passage_id": f"{sid}_b3", "box_norm": [0.05, 0.5, 0.95, 0.9], "box_px_300dpi": [125, 1875, 2375, 3375], "human_transcription_nfc": None},
                ],
            }
            _validate_gt_template_dict(tpl, sid)

            samples.append(
                {
                    "sample_id": sid,
                    "profile": "dense_marathi",
                    "publication": pub,
                    "edition_date": "2026-12-13",
                    "page_number": pno,
                    "authorization_ref": "DGIPR-test",
                    "pdf_path": str(pdf_files[pub][0]),
                    "sha256": pdf_files[pub][1],
                    "pdf_type": "scanned",
                    "reference_text_path": None,
                    "render_dpi": 300,
                    "rendered_image_path": str(png_p),
                    "rendered_image_sha256": img_files[sid][1],
                }
            )
            csv_rows.append(
                {
                    "publication": pub,
                    "document_id": f"doc-{pub}",
                    "edition_date": "2026-12-13",
                    "regional_edition": "Mumbai_City",
                    "pdf_page_number": str(pno),
                    "printed_page_number": str(pno),
                    "page_category": categories[idx],
                    "selection_rationale": "fixture",
                    "original_relative_path": pdf_p.name,
                    "source_asset_status": "DATE_AND_EDITION_VERIFIED_MAIN_ELIGIBLE",
                    "rendered_image_path": str(png_p),
                    "ground_truth_status": "PENDING_HUMAN_TRANSCRIPTION",
                }
            )

    manifest_path = tmp_path / "benchmark_input_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "dataset_name": "synthetic_12page_pilot",
                "authorization_owner": "DGIPR",
                "license_or_permission_ref": "test",
                "samples": samples,
            }
        ),
        encoding="utf-8",
    )

    loaded = load_and_validate_manifest(manifest_path, verify_files_exist=True, verify_hashes=True)
    readiness = evaluate_marathi_pilot_readiness(loaded)
    assert readiness["total_samples"] == 12
    assert readiness["verified_references"] == 0
    assert readiness["status"] == "BLOCKED"

    csv_path = tmp_path / "pilot_12page_manifest.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=REQUIRED_CSV_COLUMNS)
        w.writeheader()
        w.writerows(csv_rows)
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == REQUIRED_CSV_COLUMNS
        assert len(list(reader)) == 12


@pytest.mark.skipif(not LIVE_PILOT_DIR.is_dir(), reason="Live EUREKA_DATASET_CATALOG/benchmark_pilot directory not present.")
def test_live_12page_pilot_manifest_images_and_sqlite_integrity() -> None:
    csv_path = LIVE_PILOT_DIR / "pilot_12page_manifest.csv"
    manifest_path = LIVE_PILOT_DIR / "benchmark_input_manifest.json"
    gt_ref_dir = LIVE_PILOT_DIR / "ground_truth_references"
    assert csv_path.is_file()
    assert manifest_path.is_file()
    assert (LIVE_PILOT_DIR / "page_selection_report.md").is_file()
    assert (LIVE_PILOT_DIR / "ground_truth_guide.md").is_file()
    assert gt_ref_dir.is_dir() and list(gt_ref_dir.glob("*.txt")) == []  # Zero verified plain-text GT files yet

    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == REQUIRED_CSV_COLUMNS
        csv_rows = list(reader)
    assert len(csv_rows) == 12

    pub_counts: dict[str, int] = {}
    conn = sqlite3.connect(str(LIVE_CATALOG_DIR / "dataset_catalog.sqlite"))
    try:
        for row in csv_rows:
            pub = row["publication"]
            pno = int(row["pdf_page_number"])
            pub_counts[pub] = pub_counts.get(pub, 0) + 1
            assert pno in ALLOWED_ELIGIBLE_RANGES[pub]
            assert row["edition_date"] == "2026-12-13"
            assert row["regional_edition"] == "Mumbai_City"
            assert row["ground_truth_status"] in ("PENDING_HUMAN_TRANSCRIPTION", "PENDING_TRANSCRIPTION")
            assert Path(row["rendered_image_path"]).is_file()
            db_row = conn.execute(
                "SELECT candidate_publication, candidate_edition_date, relative_path FROM documents WHERE doc_id = ?",
                (row["document_id"],),
            ).fetchone()
            assert db_row == (pub, "2026-12-13", row["original_relative_path"])
    finally:
        conn.close()

    assert pub_counts == {"lokmat_marathi": 4, "loksatta": 4, "maharashtra_times": 4}

    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for s in raw_manifest["samples"]:
        png_p = Path(s["rendered_image_path"])
        assert png_p.is_file()
        assert compute_file_sha256(png_p) == s["rendered_image_sha256"]
        with Image.open(png_p) as im:
            assert im.mode == "RGB"
            assert im.size == (s["image_width_px"], s["image_height_px"])
        tpl_path = Path(s["ground_truth_template_json"])
        assert tpl_path.is_file()
        assert Path(s["ground_truth_template_txt"]).is_file()
        _validate_gt_template_dict(json.loads(tpl_path.read_text(encoding="utf-8")), s["sample_id"])

    drive_mounted = Path(raw_manifest["samples"][0]["pdf_path"]).is_file()
    loaded = load_and_validate_manifest(manifest_path, verify_files_exist=drive_mounted, verify_hashes=drive_mounted)
    readiness = evaluate_marathi_pilot_readiness(loaded)
    assert readiness["status"] == "BLOCKED"
    assert readiness["verified_references"] == 0
    assert readiness["total_samples"] == 12
