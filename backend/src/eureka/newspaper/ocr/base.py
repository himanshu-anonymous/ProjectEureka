"""Engine-neutral OCR abstraction for the EUREKA Newspaper subsystem."""

from __future__ import annotations

import abc
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Dict, Optional

from eureka.newspaper.enums import NewspaperExtractionMethod


class OCRFailureKind(str, Enum):
    """Classification controlling bounded worker retry vs terminal page failure."""

    RETRYABLE = "RETRYABLE"
    NON_RETRYABLE = "NON_RETRYABLE"


class OCRProcessingError(RuntimeError):
    """Structured error raised by a BaseOCREngine implementation."""

    def __init__(
        self,
        message: str,
        *,
        failure_kind: OCRFailureKind,
        error_code: str = "OCR_PROCESSING_ERROR",
        retry_after_seconds: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.failure_kind = failure_kind
        self.error_code = error_code
        self.retry_after_seconds = retry_after_seconds


class RetryableOCRError(OCRProcessingError):
    """Transient engine/runtime failure eligible for bounded retry."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "TRANSIENT_OCR_FAILURE",
        retry_after_seconds: Optional[int] = None,
    ) -> None:
        super().__init__(
            message,
            failure_kind=OCRFailureKind.RETRYABLE,
            error_code=error_code,
            retry_after_seconds=retry_after_seconds,
        )


class NonRetryableOCRError(OCRProcessingError):
    """Permanent/malformed input or unsupported failure that must not be retried."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "PERMANENT_OCR_FAILURE",
    ) -> None:
        super().__init__(
            message,
            failure_kind=OCRFailureKind.NON_RETRYABLE,
            error_code=error_code,
            retry_after_seconds=None,
        )


class RemoteOCRPending(NonRetryableOCRError):
    """Native processing finished; an external GPU coordinator owns the next step."""

    def __init__(self) -> None:
        super().__init__("Awaiting remote GPU text extraction.", error_code="OCR_REMOTE_PENDING")


@dataclass(frozen=True)
class PageProcessingRequest:
    """Engine-neutral page input passed to a BaseOCREngine."""

    edition_id: uuid.UUID
    page_id: uuid.UUID
    page_number: int
    publication_code: str
    edition_code: str
    publish_date: date
    original_asset_key: str
    original_sha256: str
    rendered_image_key: Optional[str] = None
    rendered_image_sha256: Optional[str] = None
    attempt_number: int = 1
    language: str = "mr"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OCRPageResult:
    """Normalized engine-neutral page extraction result."""

    engine_name: str
    engine_version: str
    extraction_method: NewspaperExtractionMethod
    extracted_text: str
    confidence: Optional[float] = None
    diagnostics: Dict[str, Any] = field(default_factory=dict)


def normalize_ocr_text(text: Optional[str]) -> str:
    """Normalize extracted text consistently to Unicode NFC."""
    return unicodedata.normalize("NFC", text or "")


def normalize_ocr_result(result: OCRPageResult) -> OCRPageResult:
    """Validate and normalize OCRPageResult fields uniformly across engines."""
    if not isinstance(result.engine_name, str) or not result.engine_name.strip():
        raise NonRetryableOCRError("OCR result missing engine_name.", error_code="INVALID_ENGINE_RESULT")
    if not isinstance(result.engine_version, str) or not result.engine_version.strip():
        raise NonRetryableOCRError("OCR result missing engine_version.", error_code="INVALID_ENGINE_RESULT")
    method = (
        result.extraction_method
        if isinstance(result.extraction_method, NewspaperExtractionMethod)
        else NewspaperExtractionMethod(str(result.extraction_method))
    )

    confidence = result.confidence
    if confidence is not None:
        confidence = float(confidence)
        if confidence < 0.0 or confidence > 1.0:
            raise NonRetryableOCRError(
                f"OCR confidence {confidence} must be within [0.0, 1.0].",
                error_code="INVALID_CONFIDENCE",
            )

    normalized_text = normalize_ocr_text(result.extracted_text)
    return OCRPageResult(
        engine_name=result.engine_name.strip(),
        engine_version=result.engine_version.strip(),
        extraction_method=method,
        extracted_text=normalized_text,
        confidence=confidence,
        diagnostics=dict(result.diagnostics or {}),
    )


class BaseOCREngine(abc.ABC):
    """Abstract OCR/extraction interface decoupleable from worker & persistence."""

    engine_name: str = "base_ocr"
    engine_version: str = "0.0.0"
    default_extraction_method: NewspaperExtractionMethod = NewspaperExtractionMethod.OCR

    @abc.abstractmethod
    def process_page(self, request: PageProcessingRequest) -> OCRPageResult:
        """Process one page request and return normalized output or raise OCRProcessingError."""
