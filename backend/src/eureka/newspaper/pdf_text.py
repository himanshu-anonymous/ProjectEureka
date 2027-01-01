"""Native PDF embedded text extraction and conservative usability gate (Phase 4B).

Licensing:
- Uses lazy import of permissive `pypdfium2` (BSD-3-Clause / Apache-2.0) inside `PyPDFium2TextBackend`.
- Never imports AGPL `pymupdf` (`fitz`) or generates fabricated page images.
- Preserves strict separation from Hindi vs Marathi equivalence assumptions.
"""

from __future__ import annotations

import importlib.metadata
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Protocol, Tuple

from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.ocr.base import NonRetryableOCRError, OCRPageResult, normalize_ocr_text


class TextUsabilityReasonCode(str, Enum):
    """Explicit diagnostic reason code explaining the conservative text usability verdict."""

    USABLE = "USABLE"
    EMPTY_TEXT = "EMPTY_TEXT"
    INSUFFICIENT_TEXT = "INSUFFICIENT_TEXT"
    CORRUPTED_UNICODE_GLYPHS = "CORRUPTED_UNICODE_GLYPHS"
    VISUAL_ORDER_DEVANAGARI_CORRUPTION = "VISUAL_ORDER_DEVANAGARI_CORRUPTION"
    MISSING_WORD_SPACING = "MISSING_WORD_SPACING"
    EXCESSIVE_SYMBOL_NOISE = "EXCESSIVE_SYMBOL_NOISE"
    FRAGMENTED_LAYOUT = "FRAGMENTED_LAYOUT"
    LOW_TEXT_DENSITY = "LOW_TEXT_DENSITY"


# Dependent Devanagari signs/combining marks that cannot legitimately begin a Unicode word.
LEADING_DEVANAGARI_DEPENDENT_RE = re.compile(
    r"(?:^|[\s(\[\"'‘“।.,:;!?/\-–—])[\u0901-\u0903\u093A-\u093C\u093E-\u094F\u0955-\u0957\u0962-\u0963]"
)
CONSECUTIVE_VOWEL_MATRA_RE = re.compile(r"[\u093E-\u0944\u0946-\u094C]{2,}")
MEANINGFUL_WORD_RE = re.compile(r"[\u0900-\u097FA-Za-z0-9]{2,}")


@dataclass(frozen=True)
class PDFTextUsabilityConfig:
    """Configurable conservative thresholds for deciding whether embedded PDF text can skip OCR."""

    min_char_count: int = 120
    min_meaningful_words: int = 20
    min_chars_per_100k_pt2: float = 12.0
    max_corrupted_glyph_ratio: float = 0.02
    max_leading_matra_word_ratio: float = 0.02
    max_leading_matra_words_abs: int = 3
    max_consecutive_matra_hits: int = 3
    max_avg_word_length: float = 18.0
    min_valid_script_ratio: float = 0.55
    max_symbol_noise_ratio: float = 0.35
    max_single_char_token_ratio: float = 0.45
    min_avg_line_chars_when_multiline: float = 8.0
    multiline_fragment_check_min_lines: int = 12


@dataclass(frozen=True)
class UsabilityDecision:
    """Outcome of evaluating native extracted PDF text for production usability."""

    usable: bool
    reason_code: TextUsabilityReasonCode
    reason_detail: str
    metrics: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NativePDFPageText:
    """Raw & NFC-normalized page text extracted from an original PDF without OCR."""

    page_number: int
    page_count: int
    raw_text: str
    normalized_text: str
    page_width_pt: Optional[float]
    page_height_pt: Optional[float]
    extractor_name: str
    extractor_version: str
    diagnostics: Dict[str, Any] = field(default_factory=dict)


class PDFTextBackend(Protocol):
    """Pluggable PDF text extraction backend keeping native C libraries optional in API venv."""

    def extract_page_text(self, pdf_bytes: bytes, page_number: int) -> NativePDFPageText:
        """Extract raw & NFC-normalized text for 1-based `page_number`."""


def _is_valid_script_char(ch: str) -> bool:
    code = ord(ch)
    if (0x0900 <= code <= 0x097F) or (0xA8E0 <= code <= 0xA8FF):  # Devanagari
        return True
    if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ch.isdigit():
        return True
    return False


def _is_corrupted_glyph(ch: str) -> bool:
    code = ord(ch)
    if code == 0xFFFD:  # Unicode replacement char
        return True
    if 0xE000 <= code <= 0xF8FF:  # Unicode Private Use Area (often legacy custom PDF glyph tables)
        return True
    if (code < 32 and ch not in ("\n", "\r", "\t")) or (0x7F <= code <= 0x9F):
        return True
    return False


def evaluate_native_text_usability(
    text: Optional[str],
    *,
    page_width_pt: Optional[float] = None,
    page_height_pt: Optional[float] = None,
    config: PDFTextUsabilityConfig = PDFTextUsabilityConfig(),
) -> UsabilityDecision:
    """Conservatively decide whether native PDF text is clean enough to bypass full-page OCR.

    Non-empty text alone is NEVER sufficient: visual-order Devanagari encodings (such as pre-base
    matra 'ि' placed before consonants), PUA/replacement glyphs, unspaced concatenations, heavy
    symbol noise, fragmented column dumps, and low broadsheet density all route safely to OCR.
    """
    normalized = normalize_ocr_text(text).strip()
    if not normalized:
        return UsabilityDecision(
            usable=False,
            reason_code=TextUsabilityReasonCode.EMPTY_TEXT,
            reason_detail="PDF page contains no extractable text layer.",
            metrics={"char_count": 0, "meaningful_word_count": 0},
        )

    non_ws = [ch for ch in normalized if not ch.isspace()]
    char_count = len(non_ws)
    tokens = [tok for tok in re.split(r"\s+", normalized) if tok]
    meaningful_words = MEANINGFUL_WORD_RE.findall(normalized)
    meaningful_count = len(meaningful_words)

    corrupted_count = sum(1 for ch in non_ws if _is_corrupted_glyph(ch))
    corrupted_ratio = round(corrupted_count / max(1, char_count), 4)

    valid_script_count = sum(1 for ch in non_ws if _is_valid_script_char(ch))
    valid_script_ratio = round(valid_script_count / max(1, char_count), 4)

    symbol_count = sum(1 for ch in non_ws if not ch.isalnum() and not _is_valid_script_char(ch) and not _is_corrupted_glyph(ch))
    symbol_noise_ratio = round(symbol_count / max(1, char_count), 4)

    leading_matra_hits = len(LEADING_DEVANAGARI_DEPENDENT_RE.findall(normalized))
    leading_matra_ratio = round(leading_matra_hits / max(1, len(tokens)), 4)
    consecutive_matra_hits = len(CONSECUTIVE_VOWEL_MATRA_RE.findall(normalized))

    avg_word_len = round(sum(len(t) for t in tokens) / max(1, len(tokens)), 2)
    single_char_tokens = sum(1 for t in tokens if len(t) == 1)
    single_char_ratio = round(single_char_tokens / max(1, len(tokens)), 4)

    lines = [ln.strip() for ln in normalized.splitlines() if ln.strip()]
    avg_line_chars = round(sum(len(ln) for ln in lines) / max(1, len(lines)), 2)

    char_density: Optional[float] = None
    if page_width_pt and page_height_pt and page_width_pt > 0 and page_height_pt > 0:
        char_density = round((char_count / (float(page_width_pt) * float(page_height_pt))) * 100_000.0, 3)

    metrics: Dict[str, Any] = {
        "char_count": char_count,
        "token_count": len(tokens),
        "meaningful_word_count": meaningful_count,
        "corrupted_glyph_ratio": corrupted_ratio,
        "leading_matra_words": leading_matra_hits,
        "leading_matra_ratio": leading_matra_ratio,
        "consecutive_matra_hits": consecutive_matra_hits,
        "avg_word_length": avg_word_len,
        "valid_script_ratio": valid_script_ratio,
        "symbol_noise_ratio": symbol_noise_ratio,
        "single_char_token_ratio": single_char_ratio,
        "line_count": len(lines),
        "avg_line_chars": avg_line_chars,
        "char_density_per_100k_pt2": char_density,
    }

    def _reject(code: TextUsabilityReasonCode, detail: str) -> UsabilityDecision:
        return UsabilityDecision(usable=False, reason_code=code, reason_detail=detail, metrics=metrics)

    if corrupted_ratio > config.max_corrupted_glyph_ratio:
        return _reject(
            TextUsabilityReasonCode.CORRUPTED_UNICODE_GLYPHS,
            f"Corrupted/PUA/replacement glyph ratio {corrupted_ratio:.3f} exceeds {config.max_corrupted_glyph_ratio}.",
        )

    if (
        leading_matra_hits >= config.max_leading_matra_words_abs
        or leading_matra_ratio > config.max_leading_matra_word_ratio
        or consecutive_matra_hits >= config.max_consecutive_matra_hits
    ):
        return _reject(
            TextUsabilityReasonCode.VISUAL_ORDER_DEVANAGARI_CORRUPTION,
            f"Detected visual-order Devanagari matra corruption (leading_matra_words={leading_matra_hits}, "
            f"ratio={leading_matra_ratio:.3f}, consecutive_matra_hits={consecutive_matra_hits}).",
        )

    if char_count < config.min_char_count:
        return _reject(
            TextUsabilityReasonCode.INSUFFICIENT_TEXT,
            f"Extracted text below minimum character threshold (chars={char_count}/{config.min_char_count}).",
        )

    if avg_word_len > config.max_avg_word_length:
        return _reject(
            TextUsabilityReasonCode.MISSING_WORD_SPACING,
            f"Average token length {avg_word_len} exceeds {config.max_avg_word_length}, indicating missing spaces.",
        )

    if valid_script_ratio < config.min_valid_script_ratio or symbol_noise_ratio > config.max_symbol_noise_ratio:
        return _reject(
            TextUsabilityReasonCode.EXCESSIVE_SYMBOL_NOISE,
            f"Low valid script ratio ({valid_script_ratio:.3f}) or high symbol noise ({symbol_noise_ratio:.3f}).",
        )

    if single_char_ratio > config.max_single_char_token_ratio or (
        len(lines) >= config.multiline_fragment_check_min_lines
        and avg_line_chars < config.min_avg_line_chars_when_multiline
    ):
        return _reject(
            TextUsabilityReasonCode.FRAGMENTED_LAYOUT,
            f"Fragmented extracted layout (single_char_ratio={single_char_ratio:.3f}, avg_line_chars={avg_line_chars}).",
        )

    if meaningful_count < config.min_meaningful_words:
        return _reject(
            TextUsabilityReasonCode.INSUFFICIENT_TEXT,
            f"Extracted meaningful word count below minimum threshold (words={meaningful_count}/{config.min_meaningful_words}).",
        )

    if char_density is not None and char_density < config.min_chars_per_100k_pt2:
        return _reject(
            TextUsabilityReasonCode.LOW_TEXT_DENSITY,
            f"Broadsheet character density {char_density} per 100k pt^2 is below {config.min_chars_per_100k_pt2}.",
        )

    return UsabilityDecision(
        usable=True,
        reason_code=TextUsabilityReasonCode.USABLE,
        reason_detail="Native PDF text layer passed all conservative structural and Unicode sanity checks.",
        metrics=metrics,
    )


class PyPDFium2TextBackend:
    """Permissive BSD-3-Clause / Apache-2.0 native PDF page text extractor via `pypdfium2`."""

    extractor_name = "pypdfium2_pdf_text"

    def extract_page_text(self, pdf_bytes: bytes, page_number: int) -> NativePDFPageText:
        if page_number < 1:
            raise NonRetryableOCRError(f"Invalid 1-based page_number: {page_number}", error_code="INVALID_PAGE_NUMBER")
        if not pdf_bytes:
            raise NonRetryableOCRError("PDF payload cannot be empty.", error_code="EMPTY_PDF_PAYLOAD")

        try:
            import pypdfium2 as pdfium  # Lazy import isolated to worker runtime
        except ImportError as exc:
            raise NonRetryableOCRError(
                "pypdfium2 is not installed in the current environment; install backend/requirements-newspaper-worker.txt.",
                error_code="PDF_EXTRACTOR_UNAVAILABLE",
            ) from exc

        try:
            version = importlib.metadata.version("pypdfium2")
        except Exception:
            version = "unknown"

        doc = None
        try:
            doc = pdfium.PdfDocument(pdf_bytes)
            page_count = len(doc)
            if page_count < 1:
                raise NonRetryableOCRError("PDF document contains zero pages.", error_code="EMPTY_PDF_DOCUMENT")
            if page_number > page_count:
                raise NonRetryableOCRError(
                    f"Requested page {page_number} exceeds PDF page count ({page_count}).",
                    error_code="PAGE_OUT_OF_RANGE",
                )

            page = doc[page_number - 1]
            width_pt, height_pt = page.get_size()
            textpage = page.get_textpage()
            try:
                raw_text = textpage.get_text_range() or ""
                rect_count = textpage.count_rects()
            finally:
                textpage.close()
                page.close()
        except NonRetryableOCRError:
            raise
        except Exception as exc:
            raise NonRetryableOCRError(
                f"Failed to extract native PDF text on page {page_number}: {exc}",
                error_code="PDF_TEXT_EXTRACTION_ERROR",
            ) from exc
        finally:
            if doc is not None:
                doc.close()

        normalized = normalize_ocr_text(raw_text)
        return NativePDFPageText(
            page_number=page_number,
            page_count=page_count,
            raw_text=raw_text,
            normalized_text=normalized,
            page_width_pt=float(width_pt),
            page_height_pt=float(height_pt),
            extractor_name=self.extractor_name,
            extractor_version=version,
            diagnostics={"text_rect_count": rect_count},
        )


class NativePDFTextExtractor:
    """Extracts page-specific PDF text and gates fallback vs direct PDF_TEXT persistence."""

    def __init__(
        self,
        *,
        backend: Optional[PDFTextBackend] = None,
        usability_config: PDFTextUsabilityConfig = PDFTextUsabilityConfig(),
    ) -> None:
        self.backend = backend or PyPDFium2TextBackend()
        self.usability_config = usability_config

    def extract_and_evaluate(
        self,
        pdf_bytes: bytes,
        *,
        page_number: int,
        language: str = "mr",
    ) -> Tuple[Optional[OCRPageResult], UsabilityDecision, NativePDFPageText]:
        """Extract page text, normalize to NFC, evaluate usability, and emit OCRPageResult if usable."""
        extracted = self.backend.extract_page_text(pdf_bytes, page_number)
        decision = evaluate_native_text_usability(
            extracted.normalized_text,
            page_width_pt=extracted.page_width_pt,
            page_height_pt=extracted.page_height_pt,
            config=self.usability_config,
        )
        if not decision.usable:
            return None, decision, extracted

        result = OCRPageResult(
            engine_name=extracted.extractor_name,
            engine_version=extracted.extractor_version,
            extraction_method=NewspaperExtractionMethod.PDF_TEXT,
            extracted_text=extracted.normalized_text.strip(),
            confidence=None,
            diagnostics={
                "page_number": extracted.page_number,
                "page_count": extracted.page_count,
                "language": language,
                "usability_reason": decision.reason_code.value,
                "usability_metrics": decision.metrics,
                **extracted.diagnostics,
            },
        )
        return result, decision, extracted
