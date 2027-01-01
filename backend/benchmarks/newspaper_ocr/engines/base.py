"""Swappable OCR engine abstraction for the Phase 1 Newspaper OCR benchmark."""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class EngineDiagnostics:
    """Structured runtime and diagnostic telemetry returned by an OCR engine."""

    engine_name: str
    engine_version: str
    model_version: str
    languages: List[str]
    input_image_format: str
    runtime_ms: float
    peak_tracemalloc_mb: float = 0.0
    rss_delta_mb: float = 0.0
    confidence_scale: str = "engine_native_non_comparable"
    mean_confidence: Optional[float] = None
    line_count: int = 0
    raw_metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class OCRExecutionResult:
    """Standardized OCR output container preserving raw text and normalized NFC text."""

    success: bool
    raw_text: str
    normalized_text: str
    diagnostics: EngineDiagnostics
    error: Optional[str] = None


class BaseOCREngine(abc.ABC):
    """Abstract interface for swappable newspaper OCR engines."""

    engine_name: str = "base"
    supported_languages: List[str] = []
    supported_image_formats: List[str] = ["PNG", "JPEG", "TIFF", "BMP"]

    @abc.abstractmethod
    def check_availability(self) -> Dict[str, Any]:
        """Verify binary, package, and language/model availability without failing silently."""

    @abc.abstractmethod
    def get_version_info(self) -> Dict[str, str]:
        """Return engine and model version identifiers."""

    @abc.abstractmethod
    def recognize(self, image_path: Path, languages: Optional[List[str]] = None) -> OCRExecutionResult:
        """Run OCR inference on a single rendered image file."""
