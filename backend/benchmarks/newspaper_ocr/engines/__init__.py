"""Swappable OCR engine interfaces and benchmark implementations."""

from .base import BaseOCREngine, EngineDiagnostics, OCRExecutionResult
from .paddle_engine import PaddleOCREngine
from .tesseract_engine import TesseractOCREngine

__all__ = [
    "BaseOCREngine",
    "EngineDiagnostics",
    "OCRExecutionResult",
    "TesseractOCREngine",
    "PaddleOCREngine",
]
