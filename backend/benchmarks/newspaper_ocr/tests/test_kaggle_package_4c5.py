"""Validation tests for Kaggle upload package (EUREKA_MARATHI_PILOT.zip) & GPU notebook."""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import os
import re
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from newspaper_ocr.evaluation.manifest import compute_file_sha256
from newspaper_ocr.tools.build_kaggle_upload_package import (
    WINDOWS_PATH_LEAK_RE,
    build_kaggle_upload_package,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
NOTEBOOK_PATH = (
    REPO_ROOT / "backend" / "benchmarks" / "newspaper_ocr" / "notebooks" / "eureka_kaggle_ppocrv5_marathi.ipynb"
)
LIVE_CATALOG_ROOT = Path(
    os.environ.get("EUREKA_DATASET_CATALOG_DIR") or (Path(os.environ.get("LOCALAPPDATA", "")) / "EUREKA_DATASET_CATALOG")
)
LIVE_PILOT_DIR = LIVE_CATALOG_ROOT / "benchmark_pilot"
LIVE_KAGGLE_ZIP = LIVE_CATALOG_ROOT / "kaggle_upload" / "EUREKA_MARATHI_PILOT.zip"


def _make_24_crop_fixture(tmp_path: Path) -> Path:
    pilot = tmp_path / "benchmark_pilot"
    crops_dir = pilot / "assets" / "passage_crops"
    gt_ref_dir = pilot / "ground_truth_references"
    crops_dir.mkdir(parents=True, exist_ok=True)
    gt_ref_dir.mkdir(parents=True, exist_ok=True)

    passages = []
    page_rows = []
    pubs = ["lokmat_marathi", "loksatta", "maharashtra_times"]
    for page_idx in range(12):
        pub = pubs[page_idx // 4]
        doc_id = f"doc-{page_idx // 4}"
        pdf_page = (page_idx % 4) + 1
        page_rows.append(
            {
                "publication": pub,
                "document_id": doc_id,
                "edition_date": "2026-12-13",
                "regional_edition": "Mumbai_City",
                "pdf_page_number": str(pdf_page),
                "page_category": "dense_multicolumn_marathi",
                "rendered_image_path": rf"C:\Users\fake\fullpage_{page_idx + 1}.png",
                "ground_truth_status": "PENDING_TRANSCRIPTION",
            }
        )
        for pass_no in (1, 2):
            idx = page_idx * 2 + (pass_no - 1)
            pid = f"{pub}_p{pdf_page:03d}_pass{pass_no:02d}"
            crop_path = crops_dir / f"{pid}_300dpi.png"
            Image.new("RGB", (60 + idx, 40 + idx), (245, 245, 245)).save(crop_path)
            sha = compute_file_sha256(crop_path)
            passages.append(
                {
                    "schema_version": "4c5-passage-gt-v1",
                    "passage_id": pid,
                    "sample_id": f"{pub}_p{pdf_page:03d}",
                    "publication": pub,
                    "document_id": doc_id,
                    "edition_date": "2026-12-13",
                    "regional_edition": "Mumbai_City",
                    "pdf_page_number": pdf_page,
                    "printed_page_number": str(pdf_page),
                    "passage_type": "continuous_body_news" if pass_no == 1 else "dense_body",
                    "description": f"Synthetic passage {idx + 1}",
                    "source_image_path": rf"C:\Users\fake\AppData\Local\page_{page_idx + 1}.png",
                    "source_image_sha256": "0" * 64,
                    "crop_image_path": str(crop_path),
                    "crop_image_sha256": sha,
                    "crop_box_px_300dpi": [0, 0, 60 + idx, 40 + idx],
                    "crop_box_norm": [0.0, 0.0, 0.5, 0.5],
                    "crop_width_px": 60 + idx,
                    "crop_height_px": 40 + idx,
                    "dpi": 300,
                    "color_mode": "RGB",
                    "preprocessing": "none",
                    "identical_input_policy": "Exact unenhanced 300 DPI RGB crop.",
                    "verification_status": "PENDING_TRANSCRIPTION",
                    "raw_transcription": "SHOULD_NOT_LEAK",
                    "normalized_scoring_text": "SHOULD_NOT_LEAK",
                    "entry_path": rf"C:\Users\fake\ground_truth_references\{pid}.json",
                }
            )

    (gt_ref_dir / "passage_crop_manifest.json").write_text(
        json.dumps({"schema_version": "4c5-passages-manifest-v1", "total_passages": 24, "passages": passages}, indent=2),
        encoding="utf-8",
    )

    with open(pilot / "pilot_12page_manifest.csv", "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "publication",
                "document_id",
                "edition_date",
                "regional_edition",
                "pdf_page_number",
                "page_category",
                "rendered_image_path",
                "ground_truth_status",
            ],
        )
        writer.writeheader()
        writer.writerows(page_rows)
    return pilot


def _assert_zip_valid_and_sanitized(zip_path: Path, expected_sha_map: dict[str, str] | None = None) -> None:
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = sorted(zf.namelist())
        png_names = [n for n in names if n.lower().endswith(".png")]
        pdf_names = [n for n in names if n.lower().endswith(".pdf")]

        assert len(png_names) == 24
        assert len(pdf_names) == 0
        assert all(n.startswith("passage_crops/") for n in png_names)
        assert "README.md" in names
        assert "pilot_12page_manifest.csv" in names
        assert "passage_crop_manifest.json" in names
        assert "sha256_checksums.json" in names
        assert "checksums.sha256" in names

        # Every text/JSON/CSV entry must be free of Windows paths & unfinished GT transcriptions
        for text_name in ("README.md", "pilot_12page_manifest.csv", "passage_crop_manifest.json", "sha256_checksums.json", "checksums.sha256"):
            raw = zf.read(text_name).decode("utf-8")
            assert not WINDOWS_PATH_LEAK_RE.search(raw), f"Windows path leak in {text_name}"
            assert "raw_transcription" not in raw
            assert "normalized_scoring_text" not in raw
            assert "SHOULD_NOT_LEAK" not in raw

        manifest = json.loads(zf.read("passage_crop_manifest.json").decode("utf-8"))
        checksums = json.loads(zf.read("sha256_checksums.json").decode("utf-8"))
        assert manifest["total_passages"] == 24
        assert manifest["ground_truth_included"] is False
        assert checksums["png_count"] == 24

        sha_by_rel = {item["path"]: item["sha256"] for item in checksums["files"]}
        for entry in manifest["passages"]:
            rel = entry["crop_image_relpath"]
            assert rel in png_names
            actual_sha = hashlib.sha256(zf.read(rel)).hexdigest()
            assert actual_sha == entry["crop_image_sha256"]
            assert sha_by_rel[rel] == actual_sha
            if expected_sha_map is not None:
                assert actual_sha == expected_sha_map[entry["passage_id"]]


def test_build_kaggle_upload_package_fixture_sanitization_and_tamper_guard(tmp_path: Path) -> None:
    pilot = _make_24_crop_fixture(tmp_path)
    out_zip = tmp_path / "kaggle_upload" / "EUREKA_MARATHI_PILOT.zip"

    summary = build_kaggle_upload_package(pilot, out_zip)
    assert summary["png_count"] == 24
    _assert_zip_valid_and_sanitized(out_zip)

    # Corrupting one crop PNG must fail build loudly
    first_png = next((pilot / "assets" / "passage_crops").glob("*.png"))
    first_png.write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        build_kaggle_upload_package(pilot, out_zip)


@pytest.mark.skipif(not LIVE_KAGGLE_ZIP.is_file(), reason="Live EUREKA_MARATHI_PILOT.zip not present.")
def test_live_kaggle_upload_zip_matches_24_pilot_manifest_hashes() -> None:
    # Confirm upload zip resides outside Git repository
    assert REPO_ROOT not in LIVE_KAGGLE_ZIP.resolve().parents

    live_manifest = json.loads(
        (LIVE_PILOT_DIR / "ground_truth_references" / "passage_crop_manifest.json").read_text(encoding="utf-8")
    )
    expected_sha_map = {p["passage_id"]: p["crop_image_sha256"] for p in live_manifest["passages"]}
    assert len(expected_sha_map) == 24
    _assert_zip_valid_and_sanitized(LIVE_KAGGLE_ZIP, expected_sha_map=expected_sha_map)


def test_kaggle_notebook_json_ast_and_discovery_logic(tmp_path: Path) -> None:
    assert NOTEBOOK_PATH.is_file()
    raw_text = NOTEBOOK_PATH.read_text(encoding="utf-8")
    nb = json.loads(raw_text)

    assert nb["nbformat"] == 4
    assert nb["metadata"]["language_info"]["version"] == "3.13.16"
    decoded_all = "\n".join("".join(c["source"]) for c in nb["cells"])
    assert not re.search(r"([A-Za-z]:\\(?![ntr\"'\\])|\\Users\\|\\AppData\\|ACER ASPIRE)", decoded_all, re.IGNORECASE)
    assert "KAGGLE_KEY" not in decoded_all and "GOOGLE_APPLICATION_CREDENTIALS" not in decoded_all

    code_sources = []
    for idx, cell in enumerate(nb["cells"]):
        if cell["cell_type"] == "code":
            src = "".join(cell["source"])
            ast.parse(src, filename=f"{NOTEBOOK_PATH.name}#cell{idx}")
            code_sources.append((cell.get("metadata", {}).get("eureka_cell_id"), src))

    joined_code = "\n".join(src for _, src in code_sources)
    assert "followlinks=True" in joined_code
    assert "PP-OCRv5_mobile_det" in joined_code
    assert "devanagari_PP-OCRv5_mobile_rec" in joined_code
    assert 'paddle.device.set_device("gpu:0")' in joined_code
    assert "paddle.is_compiled_with_cuda()" in joined_code
    assert "checkpoint_manifest.json" in joined_code
    assert "compute_cer" not in joined_code and "compute_wer" not in joined_code

    # Simulate Cell 2 recursive discovery & ZIP extraction against nested /kaggle/input/datasets/...
    pilot = _make_24_crop_fixture(tmp_path)
    zip_path = tmp_path / "EUREKA_MARATHI_PILOT.zip"
    build_kaggle_upload_package(pilot, zip_path)

    sim_input = tmp_path / "sim_kaggle_input"
    nested_dir = sim_input / "datasets" / "eureka_owner" / "eureka-marathi-pilot"
    nested_dir.mkdir(parents=True)
    shutil_target = nested_dir / "EUREKA_MARATHI_PILOT.zip"
    shutil_target.write_bytes(zip_path.read_bytes())

    sim_working_extract = tmp_path / "sim_working" / "eureka_input"

    cell2_src = next(src for cid, src in code_sources if cid == "input_discovery_and_hash_check")
    patched = cell2_src.replace('Path("/kaggle/input")', f"Path({str(sim_input)!r})").replace(
        "INPUT_EXTRACT_DIR", "SIM_EXTRACT_DIR"
    )
    ns: dict = {"os": os, "SIM_EXTRACT_DIR": sim_working_extract}
    exec(patched, ns)
    assert len(ns["RESOLVED_PASSAGES"]) == 24
    assert all(Path(p["resolved_png_path"]).is_file() for p in ns["RESOLVED_PASSAGES"])
