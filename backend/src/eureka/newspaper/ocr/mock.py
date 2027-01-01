"""Deterministic Mock OCR engine for Phase 4A asynchronous workflow verification.

NEVER represent text returned by this class as real OCR extraction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Tuple

from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    OCRPageResult,
    PageProcessingRequest,
    RetryableOCRError,
    normalize_ocr_result,
)

MOCK_TEXT_BANNER = "[MOCK_OCR_NOT_ACTUAL_EXTRACTION]"


@dataclass(frozen=True)
class MockPageBehavior:
    """Optional programmable outcome rule for test scenarios."""

    action: str = "success"  # "success" | "retryable_error" | "non_retryable_error"
    text: Optional[str] = None
    confidence: Optional[float] = 0.99
    extraction_method: NewspaperExtractionMethod = NewspaperExtractionMethod.MOCK
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    retry_after_seconds: Optional[int] = None


class DeterministicMockOCREngine(BaseOCREngine):
    """Test-only deterministic Mock OCR engine requiring no ML weights or network access."""

    engine_name = "deterministic_mock_ocr"
    engine_version = "mock-phase4a-v1"
    default_extraction_method = NewspaperExtractionMethod.MOCK

    def __init__(
        self,
        *,
        page_behaviors: Optional[Dict[int, MockPageBehavior]] = None,
        attempt_behaviors: Optional[Dict[Tuple[int, int], MockPageBehavior]] = None,
        custom_handler: Optional[Callable[[PageProcessingRequest], OCRPageResult]] = None,
    ) -> None:
        self.page_behaviors = dict(page_behaviors or {})
        self.attempt_behaviors = dict(attempt_behaviors or {})
        self.custom_handler = custom_handler

    def process_page(self, request: PageProcessingRequest) -> OCRPageResult:
        """Return predictable mock text or raise programmed retryable/permanent failures."""
        if self.custom_handler is not None:
            return normalize_ocr_result(self.custom_handler(request))

        rule = self.attempt_behaviors.get((request.page_number, request.attempt_number))
        if rule is None:
            rule = self.page_behaviors.get(request.page_number, MockPageBehavior())

        if rule.action == "retryable_error":
            raise RetryableOCRError(
                rule.error_message
                or f"Simulated transient mock failure on page {request.page_number} (attempt {request.attempt_number}).",
                error_code=rule.error_code or "MOCK_TRANSIENT_TIMEOUT",
                retry_after_seconds=rule.retry_after_seconds,
            )
        if rule.action == "non_retryable_error":
            raise NonRetryableOCRError(
                rule.error_message
                or f"Simulated permanent mock failure on page {request.page_number}.",
                error_code=rule.error_code or "MOCK_PERMANENT_UNSUPPORTED",
            )
        if rule.action != "success":
            raise NonRetryableOCRError(
                f"Unknown mock action {rule.action!r}.",
                error_code="MOCK_INVALID_CONFIG",
            )

        asset_marker = request.rendered_image_key or request.original_asset_key
        generated_text = rule.text or (
            f"{MOCK_TEXT_BANNER} pub={request.publication_code} edition={request.edition_code} "
            f"date={request.publish_date.isoformat()} page={request.page_number} "
            f"attempt={request.attempt_number} asset={asset_marker}"
        )
        return normalize_ocr_result(
            OCRPageResult(
                engine_name=self.engine_name,
                engine_version=self.engine_version,
                extraction_method=rule.extraction_method,
                extracted_text=generated_text,
                confidence=rule.confidence,
                diagnostics={
                    "is_mock": True,
                    "warning": "Deterministic test output only; not real Marathi/Hindi OCR.",
                    "attempt_number": request.attempt_number,
                    "source_asset_key": asset_marker,
                },
            )
        )
