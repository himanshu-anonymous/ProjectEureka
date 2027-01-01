r"""Build a sanitized, private Kaggle dataset upload ZIP for Phase 4C exploratory OCR.

Reads strictly from the local benchmark_pilot outputs outside Git, verifies all
24 passage crop PNG SHA-256 hashes against passage_crop_manifest.json, strips all
absolute Windows paths and ground-truth/transcription fields, and writes:

    %LOCALAPPDATA%\EUREKA_DATASET_CATALOG\kaggle_upload\EUREKA_MARATHI_PILOT.zip
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import zipfile
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional

_BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(_BENCH_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(_BENCH_ROOT.parent))

from newspaper_ocr.evaluation.gt_workflow import get_default_pilot_dir
from newspaper_ocr.evaluation.manifest import compute_file_sha256

WINDOWS_PATH_LEAK_RE = re.compile(r"([A-Za-z]:\\|\\Users\\|\\AppData\\|ACER ASPIRE)", re.IGNORECASE)

SAFE_PASSAGE_FIELDS: tuple[str, ...] = (
    "schema_version",
    "passage_id",
    "sample_id",
    "publication",
    "document_id",
    "edition_date",
    "regional_edition",
    "pdf_page_number",
    "printed_page_number",
    "passage_type",
    "description",
    "source_image_sha256",
    "crop_image_sha256",
    "crop_box_px_300dpi",
    "crop_box_norm",
    "crop_width_px",
    "crop_height_px",
    "dpi",
    "color_mode",
    "preprocessing",
    "identical_input_policy",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_pilot_12page_csv(src_csv_path: Path) -> bytes:
    with open(src_csv_path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"Empty CSV header in {src_csv_path}")
        keep_cols = [c for c in reader.fieldnames if c not in {"rendered_image_path", "ground_truth_status"}]
        buf = StringIO()
        writer = csv.DictWriter(buf, fieldnames=keep_cols, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            cleaned = {k: row.get(k, "") for k in keep_cols}
            for k, val in cleaned.items():
                if val and WINDOWS_PATH_LEAK_RE.search(val):
                    raise ValueError(f"Unsafe Windows path detected in {src_csv_path.name} col={k}: {val!r}")
            writer.writerow(cleaned)
    return buf.getvalue().encode("utf-8")


def _build_readme() -> bytes:
    text = """# Project EUREKA — Marathi Newspaper OCR Pilot Dataset (24 Passage Crops)

## Purpose
Private exploratory dataset for evaluating **PP-OCRv5 Devanagari OCR** (`devanagari_PP-OCRv5_mobile_rec`, `lang="mr"`) on Kaggle GPU hardware against Project EUREKA's Phase 4C 12-page Mumbai Marathi newspaper pilot (`2026-12-13` editions of *Lokmat Marathi*, *Loksatta*, and *Maharashtra Times*).

## Package Contents (Sanitized)
- `passage_crops/*.png` — Exactly **24** unenhanced `300 DPI` RGB passage crop images (`2` continuous passages per page across `12` pages).
- `passage_crop_manifest.json` — Passage IDs, publication/edition/page metadata, crop bounding boxes, and expected `crop_image_sha256` hashes.
- `pilot_12page_manifest.csv` — Page-level selection metadata for the `12` source pages.
- `sha256_checksums.json` & `checksums.sha256` — SHA-256 integrity manifest covering all packaged PNGs and metadata files.

## Explicit Exclusions & Restrictions
- **Excluded:** Full newspaper PDFs, full-page broadsheet PNGs, unfinished transcriptions, ground-truth templates, personal paths, and credentials.
- **No Accuracy Scoring:** Human ground truth remains pending. Outputs from this package are for exploratory inference, runtime, GPU memory, and qualitative inspection only (no CER/WER or engine ranking).
"""
    return text.encode("utf-8")


def build_kaggle_upload_package(
    pilot_dir: Path | str | None = None,
    output_zip_path: Path | str | None = None,
) -> Dict[str, Any]:
    """Validate hashes, sanitize manifests, and write the Kaggle upload ZIP outside Git."""
    pilot = Path(pilot_dir) if pilot_dir is not None else get_default_pilot_dir()
    gt_ref_dir = pilot / "ground_truth_references"
    src_crop_manifest_path = gt_ref_dir / "passage_crop_manifest.json"
    src_pilot_csv_path = pilot / "pilot_12page_manifest.csv"

    if not src_crop_manifest_path.is_file():
        raise FileNotFoundError(f"Missing passage_crop_manifest.json: {src_crop_manifest_path}")
    if not src_pilot_csv_path.is_file():
        raise FileNotFoundError(f"Missing pilot_12page_manifest.csv: {src_pilot_csv_path}")

    raw_manifest = json.loads(src_crop_manifest_path.read_text(encoding="utf-8"))
    raw_passages: List[Dict[str, Any]] = list(raw_manifest.get("passages", []))
    if len(raw_passages) != 24:
        raise ValueError(f"Expected exactly 24 passages in {src_crop_manifest_path}, got {len(raw_passages)}")

    if output_zip_path is None:
        out_zip = pilot.parent / "kaggle_upload" / "EUREKA_MARATHI_PILOT.zip"
    else:
        out_zip = Path(output_zip_path)
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    sanitized_passages: List[Dict[str, Any]] = []
    png_entries: List[tuple[str, Path, str, Dict[str, Any]]] = []
    seen_ids: set[str] = set()
    seen_relpaths: set[str] = set()

    for entry in raw_passages:
        pid = str(entry["passage_id"])
        if pid in seen_ids:
            raise ValueError(f"Duplicate passage_id in manifest: {pid}")
        seen_ids.add(pid)

        crop_path = Path(str(entry["crop_image_path"]))
        if not crop_path.is_file():
            fallback = pilot / "assets" / "passage_crops" / crop_path.name
            if not fallback.is_file():
                raise FileNotFoundError(f"Crop PNG missing for {pid}: {crop_path}")
            crop_path = fallback

        expected_sha = str(entry["crop_image_sha256"])
        actual_sha = compute_file_sha256(crop_path)
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch for {pid} ({crop_path.name}): expected {expected_sha}, got {actual_sha}")

        rel_posix = f"passage_crops/{crop_path.name}"
        if rel_posix in seen_relpaths:
            raise ValueError(f"Duplicate ZIP relative PNG path: {rel_posix}")
        seen_relpaths.add(rel_posix)

        safe_entry: Dict[str, Any] = {k: entry[k] for k in SAFE_PASSAGE_FIELDS if k in entry}
        safe_entry["crop_image_relpath"] = rel_posix
        safe_entry["crop_image_filename"] = crop_path.name
        sanitized_passages.append(safe_entry)
        png_entries.append((rel_posix, crop_path, actual_sha, safe_entry))

    sanitized_crop_manifest = {
        "schema_version": "4c-kaggle-pilot-package-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "package_name": "EUREKA_MARATHI_PILOT",
        "total_passages": len(sanitized_passages),
        "ground_truth_included": False,
        "notes": "Exploratory OCR benchmark package (no PDFs, no full pages, no human transcriptions, no absolute paths).",
        "passages": sanitized_passages,
    }
    manifest_bytes = json.dumps(sanitized_crop_manifest, indent=2, ensure_ascii=False).encode("utf-8")
    csv_bytes = _sanitize_pilot_12page_csv(src_pilot_csv_path)
    readme_bytes = _build_readme()

    # Check every text artifact for accidental Windows path leaks before writing ZIP
    for label, blob in [
        ("passage_crop_manifest.json", manifest_bytes),
        ("pilot_12page_manifest.csv", csv_bytes),
        ("README.md", readme_bytes),
    ]:
        decoded = blob.decode("utf-8")
        m = WINDOWS_PATH_LEAK_RE.search(decoded)
        if m:
            raise ValueError(f"Sanitization guard failed in {label}: matched {m.group(0)!r}")

    checksum_records: List[Dict[str, Any]] = []
    sha_lines: List[str] = []

    tmp_zip = out_zip.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for arcname, blob in [
                ("README.md", readme_bytes),
                ("pilot_12page_manifest.csv", csv_bytes),
                ("passage_crop_manifest.json", manifest_bytes),
            ]:
                zf.writestr(arcname, blob)
                digest = _sha256_bytes(blob)
                checksum_records.append({"path": arcname, "sha256": digest, "bytes": len(blob), "kind": "metadata"})
                sha_lines.append(f"{digest}  {arcname}")

            for rel_posix, crop_path, actual_sha, safe_entry in png_entries:
                zf.write(crop_path, arcname=rel_posix)
                checksum_records.append(
                    {
                        "path": rel_posix,
                        "sha256": actual_sha,
                        "bytes": crop_path.stat().st_size,
                        "kind": "passage_crop_png",
                        "passage_id": safe_entry["passage_id"],
                        "publication": safe_entry["publication"],
                        "pdf_page_number": safe_entry["pdf_page_number"],
                    }
                )
                sha_lines.append(f"{actual_sha}  {rel_posix}")

            checksum_json_bytes = json.dumps(
                {
                    "schema_version": "4c-kaggle-checksums-v1",
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "png_count": len(png_entries),
                    "files": checksum_records,
                },
                indent=2,
                ensure_ascii=False,
            ).encode("utf-8")
            sha_text_bytes = ("\n".join(sha_lines) + "\n").encode("utf-8")
            zf.writestr("sha256_checksums.json", checksum_json_bytes)
            zf.writestr("checksums.sha256", sha_text_bytes)

        os.replace(tmp_zip, out_zip)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise

    return {
        "zip_path": str(out_zip),
        "zip_sha256": compute_file_sha256(out_zip),
        "zip_bytes": out_zip.stat().st_size,
        "png_count": len(png_entries),
        "total_zip_entries": len(png_entries) + 5,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build EUREKA_MARATHI_PILOT.zip for private Kaggle GPU evaluation.")
    parser.add_argument("--pilot-dir", type=Path, default=get_default_pilot_dir(), help="Local benchmark_pilot directory.")
    parser.add_argument("--output-zip", type=Path, default=None, help="Output ZIP path.")
    args = parser.parse_args(argv)
    summary = build_kaggle_upload_package(args.pilot_dir, args.output_zip)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
