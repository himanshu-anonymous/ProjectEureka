"""Level 1 tests for dataset manifest validation and non-destructive image preprocessing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from newspaper_ocr.evaluation.manifest import (
    ManifestValidationError,
    compute_file_sha256,
    load_and_validate_manifest,
)
from newspaper_ocr.preprocessing.pipeline import PreprocessingVariant, apply_preprocessing


def test_manifest_validation_happy_path(tmp_path: Path) -> None:
    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%fake-content\n")
    ref_file = tmp_path / "sample.txt"
    ref_file.write_text("महाराष्ट्र शासन", encoding="utf-8")

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "dataset_name": "test_ds",
                "authorization_owner": "DGIPR QA",
                "license_or_permission_ref": "AUTH-TEST-001",
                "samples": [
                    {
                        "sample_id": "page_a",
                        "profile": "dense_marathi",
                        "publication": "Loksatta",
                        "edition_date": "2026-01-01",
                        "page_number": 1,
                        "authorization_ref": "AUTH-TEST-001",
                        "pdf_path": "sample.pdf",
                        "sha256": compute_file_sha256(pdf_file),
                        "pdf_type": "scanned",
                        "reference_text_path": "sample.txt",
                        "render_dpi": 300,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    loaded = load_and_validate_manifest(manifest_path, verify_files_exist=True, verify_hashes=True)
    assert loaded.dataset_name == "test_ds"
    assert len(loaded.samples) == 1
    assert loaded.samples[0].has_reference_transcription() is True


def test_manifest_rejects_path_traversal_and_hash_mismatch(tmp_path: Path) -> None:
    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n")
    manifest_path = tmp_path / "manifest.json"

    base_payload = {
        "dataset_name": "test_ds",
        "authorization_owner": "DGIPR QA",
        "license_or_permission_ref": "AUTH-TEST-001",
        "samples": [
            {
                "sample_id": "page_a",
                "profile": "dense_marathi",
                "publication": "Lokmat",
                "edition_date": "2026-01-01",
                "page_number": 1,
                "authorization_ref": "AUTH-TEST-001",
                "pdf_path": "../escape.pdf",
                "sha256": "0" * 64,
                "pdf_type": "scanned",
            }
        ],
    }
    manifest_path.write_text(json.dumps(base_payload), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="escapes manifest directory"):
        load_and_validate_manifest(manifest_path)

    base_payload["samples"][0]["pdf_path"] = "sample.pdf"
    manifest_path.write_text(json.dumps(base_payload), encoding="utf-8")
    with pytest.raises(ManifestValidationError, match="SHA-256 mismatch"):
        load_and_validate_manifest(manifest_path)


def test_manifest_rejects_invalid_pdf_type_and_bad_dpi(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "dataset_name": "test_ds",
                "authorization_owner": "DGIPR QA",
                "license_or_permission_ref": "AUTH-TEST-001",
                "samples": [
                    {
                        "sample_id": "page_a",
                        "profile": "dense_marathi",
                        "publication": "Sakal",
                        "edition_date": "2026-01-01",
                        "page_number": 1,
                        "authorization_ref": "AUTH-TEST-001",
                        "pdf_path": "missing.pdf",
                        "sha256": "a" * 64,
                        "pdf_type": "unknown_type",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ManifestValidationError, match="invalid pdf_type"):
        load_and_validate_manifest(manifest_path, verify_files_exist=False)


def test_preprocessing_preserves_original_and_generates_all_variants(tmp_path: Path, synthetic_png: Path) -> None:
    pytest.importorskip("numpy")
    original_bytes = synthetic_png.read_bytes()

    with pytest.raises(ValueError, match="Refusing to overwrite original image"):
        apply_preprocessing(synthetic_png, synthetic_png, PreprocessingVariant.GRAYSCALE)

    for variant in (
        PreprocessingVariant.ORIGINAL,
        PreprocessingVariant.GRAYSCALE,
        PreprocessingVariant.CONTRAST,
        PreprocessingVariant.ADAPTIVE_THRESHOLD,
    ):
        out_path = tmp_path / f"out_{variant.value}.png"
        asset = apply_preprocessing(synthetic_png, out_path, variant)
        assert asset.output_path.is_file()
        assert asset.width_px == 800
        assert asset.height_px == 300
        assert asset.file_size_bytes > 0

    assert synthetic_png.read_bytes() == original_bytes
