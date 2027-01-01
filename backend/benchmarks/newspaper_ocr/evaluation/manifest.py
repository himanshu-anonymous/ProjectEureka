"""Strict dataset manifest validation for Phase 1 OCR benchmark."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

ALLOWED_PDF_TYPES = {"text", "scanned", "hybrid"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ManifestValidationError(ValueError):
    """Raised when a benchmark dataset manifest or sample entry is invalid."""


@dataclass(frozen=True)
class SampleManifestEntry:
    """Validated metadata and provenance for a single benchmark page."""

    sample_id: str
    profile: str
    publication: str
    edition_date: str
    page_number: int
    authorization_ref: str
    pdf_path: Path
    sha256: str
    pdf_type: str
    reference_text_path: Optional[Path]
    render_dpi: int = 300
    notes: str = ""

    def has_reference_transcription(self) -> bool:
        return self.reference_text_path is not None and self.reference_text_path.is_file()


@dataclass(frozen=True)
class DatasetManifest:
    """Validated Phase 1 benchmark dataset manifest."""

    dataset_name: str
    authorization_owner: str
    license_or_permission_ref: str
    samples: List[SampleManifestEntry]
    manifest_dir: Path


def compute_file_sha256(file_path: Path) -> str:
    """Stream SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_and_validate_manifest(
    manifest_path: Path,
    verify_files_exist: bool = True,
    verify_hashes: bool = True,
) -> DatasetManifest:
    """Load and validate a Phase 1 dataset manifest JSON file."""
    if not manifest_path.is_file():
        raise ManifestValidationError(f"Manifest file not found: {manifest_path}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ManifestValidationError(f"Malformed manifest JSON at {manifest_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ManifestValidationError("Manifest root must be a JSON object.")

    for key in ("dataset_name", "authorization_owner", "license_or_permission_ref", "samples"):
        if not raw.get(key):
            raise ManifestValidationError(f"Manifest missing required field: '{key}'")

    samples_raw = raw["samples"]
    if not isinstance(samples_raw, list) or not samples_raw:
        raise ManifestValidationError("'samples' must be a non-empty list.")

    base_dir = manifest_path.resolve().parent
    seen_ids = set()
    entries: List[SampleManifestEntry] = []

    for idx, item in enumerate(samples_raw):
        if not isinstance(item, dict):
            raise ManifestValidationError(f"Sample at index {idx} must be an object.")

        sample_id = str(item.get("sample_id", "")).strip()
        if not sample_id:
            raise ManifestValidationError(f"Sample at index {idx} missing 'sample_id'.")
        if sample_id in seen_ids:
            raise ManifestValidationError(f"Duplicate sample_id '{sample_id}' in manifest.")
        seen_ids.add(sample_id)

        for req in ("profile", "publication", "edition_date", "authorization_ref", "pdf_path", "sha256", "pdf_type"):
            if not str(item.get(req, "")).strip():
                raise ManifestValidationError(f"Sample '{sample_id}' missing required field '{req}'.")

        page_number = item.get("page_number")
        if not isinstance(page_number, int) or page_number < 1:
            raise ManifestValidationError(f"Sample '{sample_id}' invalid page_number: {page_number!r}")

        pdf_type = str(item["pdf_type"]).strip().lower()
        if pdf_type not in ALLOWED_PDF_TYPES:
            raise ManifestValidationError(
                f"Sample '{sample_id}' invalid pdf_type '{pdf_type}'. Must be one of {sorted(ALLOWED_PDF_TYPES)}."
            )

        sha256 = str(item["sha256"]).strip().lower()
        if not SHA256_RE.match(sha256):
            raise ManifestValidationError(f"Sample '{sample_id}' invalid SHA-256 hex digest.")

        render_dpi = int(item.get("render_dpi", 300))
        if render_dpi < 72 or render_dpi > 600:
            raise ManifestValidationError(f"Sample '{sample_id}' render_dpi out of safe range (72..600): {render_dpi}")

        pdf_rel = Path(str(item["pdf_path"]))
        pdf_abs = (base_dir / pdf_rel).resolve() if not pdf_rel.is_absolute() else pdf_rel.resolve()
        # Prevent relative traversal escaping manifest directory
        if not pdf_rel.is_absolute() and not pdf_abs.is_relative_to(base_dir):
            raise ManifestValidationError(f"Sample '{sample_id}' pdf_path escapes manifest directory: {pdf_rel}")

        ref_raw = item.get("reference_text_path")
        ref_abs: Optional[Path] = None
        if ref_raw:
            ref_rel = Path(str(ref_raw))
            ref_abs = (base_dir / ref_rel).resolve() if not ref_rel.is_absolute() else ref_rel.resolve()
            if not ref_rel.is_absolute() and not ref_abs.is_relative_to(base_dir):
                raise ManifestValidationError(
                    f"Sample '{sample_id}' reference_text_path escapes manifest directory: {ref_rel}"
                )

        if verify_files_exist:
            if not pdf_abs.is_file():
                raise ManifestValidationError(f"Sample '{sample_id}' PDF file not found: {pdf_abs}")
            if verify_hashes:
                actual_sha = compute_file_sha256(pdf_abs)
                if actual_sha != sha256:
                    raise ManifestValidationError(
                        f"Sample '{sample_id}' SHA-256 mismatch: expected {sha256}, got {actual_sha}"
                    )
            if ref_abs is not None and not ref_abs.is_file():
                raise ManifestValidationError(f"Sample '{sample_id}' reference text file not found: {ref_abs}")

        entries.append(
            SampleManifestEntry(
                sample_id=sample_id,
                profile=str(item["profile"]).strip(),
                publication=str(item["publication"]).strip(),
                edition_date=str(item["edition_date"]).strip(),
                page_number=page_number,
                authorization_ref=str(item["authorization_ref"]).strip(),
                pdf_path=pdf_abs,
                sha256=sha256,
                pdf_type=pdf_type,
                reference_text_path=ref_abs,
                render_dpi=render_dpi,
                notes=str(item.get("notes", "")).strip(),
            )
        )

    return DatasetManifest(
        dataset_name=str(raw["dataset_name"]).strip(),
        authorization_owner=str(raw["authorization_owner"]).strip(),
        license_or_permission_ref=str(raw["license_or_permission_ref"]).strip(),
        samples=entries,
        manifest_dir=base_dir,
    )
