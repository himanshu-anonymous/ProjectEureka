"""Controlled region crop generation from 300 DPI rendered newspaper pages (Phase 1 Stage B).

Always preserves original 300 DPI page images untouched. Records exact crop coordinates,
actual DPI, pixel dimensions, and SHA-256 digests so resolution changes are never hidden.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..evaluation.manifest import compute_file_sha256


@dataclass(frozen=True)
class CropRegionSpec:
    """Deterministic bounding box in 300 DPI source image pixel coordinates."""

    region_id: str
    page_number: int
    x: int
    y: int
    width: int
    height: int
    source_dpi: int = 300
    description: str = ""


@dataclass(frozen=True)
class CroppedRegionAsset:
    """Generated regional image artifact with explicit provenance and resolution metadata."""

    region_id: str
    source_image_path: Path
    output_path: Path
    source_dpi: int
    actual_dpi: int
    x: int
    y: int
    width_px: int
    height_px: int
    sha256: str
    file_size_bytes: int
    crop_ms: float


def extract_region_crop(
    source_image_path: Path,
    output_path: Path,
    spec: CropRegionSpec,
    target_dpi: Optional[int] = None,
) -> CroppedRegionAsset:
    """Extract a non-destructive rectangular crop and optional lower-DPI copy."""
    if not source_image_path.is_file():
        raise FileNotFoundError(f"Source 300 DPI image not found: {source_image_path}")
    if spec.width < 64 or spec.height < 64:
        raise ValueError(f"Crop dimensions too small: {spec.width}x{spec.height}")
    if spec.x < 0 or spec.y < 0:
        raise ValueError(f"Crop origin must be non-negative: ({spec.x}, {spec.y})")

    actual_dpi = target_dpi if target_dpi is not None else spec.source_dpi
    if actual_dpi < 72 or actual_dpi > spec.source_dpi:
        raise ValueError(
            f"target_dpi ({actual_dpi}) must be between 72 and source_dpi ({spec.source_dpi})."
        )
    if source_image_path.resolve() == output_path.resolve():
        raise ValueError("Refusing to overwrite original rendered page image with crop.")

    from PIL import Image

    t0 = time.perf_counter()
    with Image.open(source_image_path) as img:
        src_w, src_h = img.size
        x1 = spec.x + spec.width
        y1 = spec.y + spec.height
        if x1 > src_w or y1 > src_h:
            raise ValueError(
                f"Crop box ({spec.x},{spec.y})..({x1},{y1}) exceeds source image size {src_w}x{src_h}."
            )
        cropped = img.crop((spec.x, spec.y, x1, y1))
        if actual_dpi != spec.source_dpi:
            scale = actual_dpi / float(spec.source_dpi)
            new_w = max(1, int(round(cropped.width * scale)))
            new_h = max(1, int(round(cropped.height * scale)))
            cropped = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(output_path, format="PNG")
        out_w, out_h = cropped.size

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return CroppedRegionAsset(
        region_id=spec.region_id,
        source_image_path=source_image_path,
        output_path=output_path,
        source_dpi=spec.source_dpi,
        actual_dpi=actual_dpi,
        x=spec.x,
        y=spec.y,
        width_px=int(out_w),
        height_px=int(out_h),
        sha256=compute_file_sha256(output_path),
        file_size_bytes=output_path.stat().st_size,
        crop_ms=elapsed_ms,
    )
