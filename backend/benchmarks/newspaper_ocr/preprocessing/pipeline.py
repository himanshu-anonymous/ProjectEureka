"""Non-destructive image preprocessing variants for Marathi newspaper OCR benchmarking.

Always preserves the original rendered page image untouched on disk and writes
derived preprocessing variants to separate paths.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class PreprocessingVariant(str, Enum):
    """Candidate preprocessing configurations required by Phase 1 B7."""

    ORIGINAL = "original"
    GRAYSCALE = "grayscale"
    CONTRAST = "contrast"
    ADAPTIVE_THRESHOLD = "adaptive_threshold"


@dataclass(frozen=True)
class PreprocessedImageAsset:
    """Output metadata for a single preprocessing pass."""

    variant: PreprocessingVariant
    source_path: Path
    output_path: Path
    width_px: int
    height_px: int
    file_size_bytes: int
    preprocessing_ms: float
    settings: dict


def _adaptive_threshold_numpy(gray_arr, window_size: int = 31, offset: int = 12):
    """Compute local-mean adaptive threshold using integral images (preserves thin Devanagari strokes)."""
    import numpy as np

    if window_size % 2 == 0:
        window_size += 1
    r = window_size // 2
    img = gray_arr.astype(np.float64)
    padded = np.pad(img, ((r, r), (r, r)), mode="edge")

    # 2D summed-area table with zero border row/col
    sat = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.float64)
    sat[1:, 1:] = padded.cumsum(axis=0).cumsum(axis=1)

    h, w = img.shape
    y1 = np.arange(0, h)[:, None]
    y2 = y1 + window_size
    x1 = np.arange(0, w)[None, :]
    x2 = x1 + window_size

    window_sum = sat[y2, x2] - sat[y1, x2] - sat[y2, x1] + sat[y1, x1]
    local_mean = window_sum / float(window_size * window_size)

    binary = np.where(img > (local_mean - offset), 255, 0).astype(np.uint8)
    return binary


def apply_preprocessing(
    source_image_path: Path,
    output_path: Path,
    variant: PreprocessingVariant,
    contrast_factor: float = 1.35,
    adaptive_window: int = 31,
    adaptive_offset: int = 12,
) -> PreprocessedImageAsset:
    """Produce a preprocessed image copy without mutating source_image_path."""
    if not source_image_path.is_file():
        raise FileNotFoundError(f"Source image not found: {source_image_path}")
    if source_image_path.resolve() == output_path.resolve() and variant != PreprocessingVariant.ORIGINAL:
        raise ValueError("Refusing to overwrite original image with a derived preprocessing variant.")

    from PIL import Image, ImageEnhance, ImageOps
    import numpy as np

    t0 = time.perf_counter()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(source_image_path) as img:
        settings: dict = {"variant": variant.value}
        if variant == PreprocessingVariant.ORIGINAL:
            out_img = img.copy()
        elif variant == PreprocessingVariant.GRAYSCALE:
            out_img = ImageOps.grayscale(img)
        elif variant == PreprocessingVariant.CONTRAST:
            gray = ImageOps.grayscale(img)
            out_img = ImageEnhance.Contrast(gray).enhance(contrast_factor)
            settings["contrast_factor"] = contrast_factor
        elif variant == PreprocessingVariant.ADAPTIVE_THRESHOLD:
            gray = ImageOps.grayscale(img)
            arr = np.asarray(gray)
            bin_arr = _adaptive_threshold_numpy(arr, window_size=adaptive_window, offset=adaptive_offset)
            out_img = Image.fromarray(bin_arr, mode="L")
            settings["adaptive_window"] = adaptive_window
            settings["adaptive_offset"] = adaptive_offset
        else:
            raise ValueError(f"Unsupported preprocessing variant: {variant}")

        if output_path.resolve() != source_image_path.resolve():
            out_img.save(output_path, format="PNG")
        width_px, height_px = out_img.size

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return PreprocessedImageAsset(
        variant=variant,
        source_path=source_image_path,
        output_path=output_path,
        width_px=width_px,
        height_px=height_px,
        file_size_bytes=output_path.stat().st_size,
        preprocessing_ms=elapsed_ms,
        settings=settings,
    )
