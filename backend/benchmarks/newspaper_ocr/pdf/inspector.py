"""PyMuPDF PDF page inspector, text-layer usability evaluator, and page renderer.

Limitations of page-level usability heuristics (explicitly documented for V1):
- Heuristics estimate whether an embedded text layer is sufficiently complete to skip OCR.
- A page with sparse editorial layout (e.g., large single photo + short editorial) can look
  structurally similar to a hybrid page (selectable masthead + scanned body image).
- Small text captions burned into photographs are not detected as missing unless image coverage
  and low text density trigger OCR fallback.
- Does NOT perform article region segmentation or bounding-box article clipping.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

from ..evaluation.normalization import normalize_nfc


class PDFInspectionError(RuntimeError):
    """Raised when a PDF cannot be opened, parsed, or rendered."""


class TextLayerVerdict(str, Enum):
    """Classification of a PDF page's embedded text layer."""

    TEXT_USABLE = "TEXT_USABLE"
    SCANNED_NO_TEXT = "SCANNED_NO_TEXT"
    HYBRID_INCOMPLETE = "HYBRID_INCOMPLETE"


@dataclass(frozen=True)
class UsabilityThresholds:
    """Configurable thresholds for page-level PDF text-layer usability checks."""

    min_char_count: int = 120
    min_meaningful_words: int = 20
    max_corrupted_symbol_ratio: float = 0.05
    min_spatial_text_coverage: float = 0.08
    hybrid_image_coverage_threshold: float = 0.25
    min_text_to_image_coverage_ratio: float = 0.35


@dataclass(frozen=True)
class PDFPageInspection:
    """Detailed text-layer diagnostics and usability verdict for one PDF page."""

    page_number: int
    page_count: int
    width_pt: float
    height_pt: float
    char_count: int
    meaningful_word_count: int
    char_density_per_100k_pt2: float
    devanagari_ratio: float
    latin_ratio: float
    digit_ratio: float
    corrupted_symbol_ratio: float
    spatial_text_coverage: float
    image_coverage: float
    image_count: int
    verdict: TextLayerVerdict
    use_embedded_text: bool
    reason: str
    extracted_text: str
    inspection_ms: float


@dataclass(frozen=True)
class RenderedPageAsset:
    """Metadata for a rendered PNG image preserved on disk."""

    image_path: Path
    dpi: int
    width_px: int
    height_px: int
    file_size_bytes: int
    render_ms: float


MEANINGFUL_WORD_RE = re.compile(r"[\u0900-\u097FA-Za-z0-9]{2,}")


def _is_devanagari(ch: str) -> bool:
    code = ord(ch)
    return (0x0900 <= code <= 0x097F) or (0xA8E0 <= code <= 0xA8FF)


def _is_corrupted_symbol(ch: str) -> bool:
    code = ord(ch)
    if code == 0xFFFD:  # Unicode replacement character
        return True
    if 0xE000 <= code <= 0xF8FF:  # Private Use Area (often legacy broken fonts)
        return True
    if code < 32 and ch not in ("\n", "\r", "\t"):
        return True
    return False


def _rect_area(rect) -> float:
    w = max(0.0, float(rect[2]) - float(rect[0]))
    h = max(0.0, float(rect[3]) - float(rect[1]))
    return w * h


def _clipped_rect_area(r, page_w: float, page_h: float) -> float:
    x0 = max(0.0, min(page_w, float(r[0])))
    y0 = max(0.0, min(page_h, float(r[1])))
    x1 = max(0.0, min(page_w, float(r[2])))
    y1 = max(0.0, min(page_h, float(r[3])))
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def inspect_pdf_page(
    pdf_path: Path,
    page_number: int = 1,
    thresholds: UsabilityThresholds = UsabilityThresholds(),
) -> PDFPageInspection:
    """Inspect a PDF page using PyMuPDF and evaluate whether its text layer is usable."""
    if not pdf_path.is_file():
        raise PDFInspectionError(f"PDF file not found: {pdf_path}")
    if page_number < 1:
        raise PDFInspectionError(f"Invalid 1-based page_number: {page_number}")

    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise PDFInspectionError("PyMuPDF (fitz) is not installed in this environment.") from exc

    t0 = time.perf_counter()
    try:
        doc = fitz.open(str(pdf_path))
    except Exception as exc:
        raise PDFInspectionError(f"Failed to open PDF '{pdf_path.name}': {exc}") from exc

    try:
        page_count = len(doc)
        if page_count == 0:
            raise PDFInspectionError(f"PDF '{pdf_path.name}' contains 0 pages.")
        if page_number > page_count:
            raise PDFInspectionError(
                f"Requested page {page_number} out of range for '{pdf_path.name}' ({page_count} pages)."
            )

        page = doc[page_number - 1]
        rect = page.rect
        page_w = max(1.0, float(rect.width))
        page_h = max(1.0, float(rect.height))
        page_area = page_w * page_h

        raw_text = page.get_text("text") or ""
        normalized_text = normalize_nfc(raw_text).strip()
        non_ws_chars = [ch for ch in normalized_text if not ch.isspace()]
        char_count = len(non_ws_chars)
        words = MEANINGFUL_WORD_RE.findall(normalized_text)
        meaningful_word_count = len(words)

        dev_count = sum(1 for ch in non_ws_chars if _is_devanagari(ch))
        latin_count = sum(1 for ch in non_ws_chars if ("A" <= ch <= "Z") or ("a" <= ch <= "z"))
        digit_count = sum(1 for ch in non_ws_chars if ch.isdigit() or ("\u0966" <= ch <= "\u096F"))
        corrupted_count = sum(1 for ch in non_ws_chars if _is_corrupted_symbol(ch))

        denom = max(1, char_count)
        devanagari_ratio = round(dev_count / denom, 4) if char_count else 0.0
        latin_ratio = round(latin_count / denom, 4) if char_count else 0.0
        digit_ratio = round(digit_count / denom, 4) if char_count else 0.0
        corrupted_ratio = round(corrupted_count / denom, 4) if char_count else 0.0
        char_density = round((char_count / page_area) * 100_000.0, 3)

        # Spatial coverage of text blocks (block_type == 0)
        blocks = page.get_text("blocks") or []
        text_area_sum = 0.0
        for b in blocks:
            # PyMuPDF tuple: (x0, y0, x1, y1, text, block_no, block_type)
            if len(b) >= 7 and b[6] == 0 and str(b[4]).strip():
                text_area_sum += _clipped_rect_area(b[:4], page_w, page_h)
        spatial_text_coverage = round(min(1.0, text_area_sum / page_area), 4)

        # Embedded image bbox coverage
        images_info = page.get_image_info(xrefs=True) or []
        img_area_sum = 0.0
        for info in images_info:
            bbox = info.get("bbox")
            if bbox:
                img_area_sum += _clipped_rect_area(bbox, page_w, page_h)
        image_coverage = round(min(1.0, img_area_sum / page_area), 4)
        image_count = len(images_info)

        # Evaluate verdict
        if char_count < thresholds.min_char_count or meaningful_word_count < thresholds.min_meaningful_words:
            if char_count == 0 and image_count == 0:
                verdict = TextLayerVerdict.SCANNED_NO_TEXT
                reason = "Page has no extractable text and no embedded images (blank or vector-only page)."
            elif char_count == 0:
                verdict = TextLayerVerdict.SCANNED_NO_TEXT
                reason = f"No text layer found ({image_count} embedded image(s), image_coverage={image_coverage:.2f})."
            else:
                verdict = TextLayerVerdict.SCANNED_NO_TEXT
                reason = (
                    f"Text layer too sparse (chars={char_count} < {thresholds.min_char_count} "
                    f"or words={meaningful_word_count} < {thresholds.min_meaningful_words})."
                )
            use_embedded = False
        elif corrupted_ratio > thresholds.max_corrupted_symbol_ratio:
            verdict = TextLayerVerdict.HYBRID_INCOMPLETE
            use_embedded = False
            reason = (
                f"Text layer contains excessive corrupted/PUA glyphs "
                f"(corrupted_ratio={corrupted_ratio:.3f} > {thresholds.max_corrupted_symbol_ratio})."
            )
        elif (
            image_coverage >= thresholds.hybrid_image_coverage_threshold
            and (
                spatial_text_coverage < thresholds.min_spatial_text_coverage
                or (spatial_text_coverage / max(0.01, image_coverage)) < thresholds.min_text_to_image_coverage_ratio
            )
        ):
            verdict = TextLayerVerdict.HYBRID_INCOMPLETE
            use_embedded = False
            reason = (
                f"Hybrid page suspected: large embedded image coverage ({image_coverage:.2f}) "
                f"with low spatial text coverage ({spatial_text_coverage:.2f})."
            )
        else:
            verdict = TextLayerVerdict.TEXT_USABLE
            use_embedded = True
            reason = (
                f"Embedded text layer usable (chars={char_count}, words={meaningful_word_count}, "
                f"spatial_text_coverage={spatial_text_coverage:.2f})."
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return PDFPageInspection(
            page_number=page_number,
            page_count=page_count,
            width_pt=round(page_w, 2),
            height_pt=round(page_h, 2),
            char_count=char_count,
            meaningful_word_count=meaningful_word_count,
            char_density_per_100k_pt2=char_density,
            devanagari_ratio=devanagari_ratio,
            latin_ratio=latin_ratio,
            digit_ratio=digit_ratio,
            corrupted_symbol_ratio=corrupted_ratio,
            spatial_text_coverage=spatial_text_coverage,
            image_coverage=image_coverage,
            image_count=image_count,
            verdict=verdict,
            use_embedded_text=use_embedded,
            reason=reason,
            extracted_text=normalized_text,
            inspection_ms=elapsed_ms,
        )
    finally:
        doc.close()


def render_pdf_page(
    pdf_path: Path,
    output_path: Path,
    page_number: int = 1,
    dpi: int = 300,
) -> RenderedPageAsset:
    """Render a 1-based PDF page to PNG at the requested DPI, preserving the image on disk."""
    if dpi < 72 or dpi > 600:
        raise PDFInspectionError(f"Unsupported rendering DPI: {dpi} (allowed 72..600).")
    if not pdf_path.is_file():
        raise PDFInspectionError(f"PDF file not found: {pdf_path}")

    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise PDFInspectionError("PyMuPDF (fitz) is not installed in this environment.") from exc

    t0 = time.perf_counter()
    try:
        doc = fitz.open(str(pdf_path))
    except Exception as exc:
        raise PDFInspectionError(f"Failed to open PDF '{pdf_path.name}' for rendering: {exc}") from exc

    try:
        if page_number < 1 or page_number > len(doc):
            raise PDFInspectionError(
                f"Page {page_number} out of range for '{pdf_path.name}' ({len(doc)} pages)."
            )
        page = doc[page_number - 1]
        scale = dpi / 72.0
        matrix = fitz.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix, alpha=False)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(output_path))
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        size_bytes = output_path.stat().st_size

        return RenderedPageAsset(
            image_path=output_path,
            dpi=dpi,
            width_px=int(pix.width),
            height_px=int(pix.height),
            file_size_bytes=int(size_bytes),
            render_ms=elapsed_ms,
        )
    finally:
        doc.close()
