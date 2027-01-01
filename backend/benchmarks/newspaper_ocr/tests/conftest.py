"""Shared pytest configuration and synthetic fixture builders for Phase 1 benchmark tests."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure `newspaper_ocr` package is importable regardless of pytest invocation cwd.
_BENCHMARKS_ROOT = Path(__file__).resolve().parents[2]
if str(_BENCHMARKS_ROOT) not in sys.path:
    sys.path.insert(0, str(_BENCHMARKS_ROOT))


def has_fitz() -> bool:
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def has_pillow_and_numpy() -> bool:
    try:
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        return False


def make_synthetic_image(output_path: Path, text_lines: list[str] | None = None, width: int = 800, height: int = 300) -> Path:
    """Create a deterministic synthetic PNG image (optionally containing English/numeric lines)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 30
    for line in (text_lines or ["EUREKA SYNTHETIC HARNESS TEST 2026"]):
        draw.text((30, y), line, fill=(0, 0, 0))
        y += 32
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    return output_path


def make_text_pdf(output_path: Path, body_lines: list[str]) -> Path:
    """Build a synthetic text-based PDF page via PyMuPDF."""
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    text_block = "\n".join(body_lines)
    page.insert_textbox(fitz.Rect(40, 40, 555, 780), text_block, fontsize=11)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()
    return output_path


def make_scanned_pdf(output_path: Path, image_path: Path) -> Path:
    """Build a synthetic scanned image-only PDF with zero text layer."""
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(fitz.Rect(20, 20, 575, 822), filename=str(image_path))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()
    return output_path


def make_hybrid_pdf(output_path: Path, image_path: Path, header_lines: list[str]) -> Path:
    """Build a synthetic hybrid PDF: small selectable text header + large scanned image body."""
    import fitz

    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(fitz.Rect(40, 30, 555, 110), "\n".join(header_lines), fontsize=11)
    page.insert_image(fitz.Rect(40, 130, 555, 810), filename=str(image_path))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    doc.close()
    return output_path


@pytest.fixture
def synthetic_png(tmp_path: Path) -> Path:
    pytest.importorskip("PIL")
    return make_synthetic_image(tmp_path / "synthetic.png")
