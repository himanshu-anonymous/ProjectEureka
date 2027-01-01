"""Google Cloud Document AI Enterprise OCR benchmark wrapper reusing the Phase 1 contract."""

from __future__ import annotations

import importlib.util
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..evaluation.normalization import normalize_nfc
from .base import BaseOCREngine, EngineDiagnostics, OCRExecutionResult


class DocumentAIBenchmarkEngine(BaseOCREngine):
    """Benchmark runner adapter delegating to production-compatible DocumentAIOCREngine."""

    engine_name = "google_document_ai"
    supported_languages = ["mr", "hi", "en"]
    supported_image_formats = ["PNG", "JPEG", "TIFF", "PDF"]

    def __init__(
        self,
        *,
        project_id: str,
        location: str = "asia-south1",
        processor_id: str,
        processor_version: Optional[str] = None,
        external_enabled: bool = False,
        client: Optional[Any] = None,
    ) -> None:
        self.project_id = project_id
        self.location = location
        self.processor_id = processor_id
        self.processor_version = processor_version
        self.external_enabled = external_enabled
        self.client = client

    def check_availability(self) -> Dict[str, Any]:
        try:
            pkg_available = (
                importlib.util.find_spec("google") is not None
                and importlib.util.find_spec("google.cloud.documentai_v1") is not None
            )
        except ModuleNotFoundError:
            pkg_available = False
        ready = (self.client is not None or pkg_available) and self.external_enabled
        return {
            "engine": self.engine_name,
            "package_installed": pkg_available,
            "external_enabled": self.external_enabled,
            "location": self.location,
            "processor_id": self.processor_id,
            "processor_version": self.processor_version,
            "ready": ready,
        }

    def get_version_info(self) -> Dict[str, str]:
        return {
            "engine_name": self.engine_name,
            "engine_version": f"{self.location}:{self.processor_id}@{self.processor_version or 'default'}",
            "model_version": self.processor_version or "default",
        }

    def recognize(self, image_path: Path, languages: Optional[List[str]] = None) -> OCRExecutionResult:
        t0 = time.perf_counter()
        langs = languages or ["mr"]
        try:
            from eureka.core.config import Settings
            from eureka.newspaper.ocr.base import PageProcessingRequest
            from eureka.newspaper.ocr.document_ai import DocumentAIConfig, DocumentAIOCREngine

            raw_bytes = image_path.read_bytes()
            ext = image_path.suffix.lower() or ".png"
            docai_cfg = DocumentAIConfig(
                project_id=self.project_id,
                location=self.location,
                processor_id=self.processor_id,
                processor_version=self.processor_version,
                external_enabled=self.external_enabled,
            )
            fake_settings = Settings(
                NEWSPAPER_PIPELINE_ENABLED=True,
                NEWSPAPER_OCR_EXTERNAL_ENABLED=self.external_enabled,
            )
            adapter = DocumentAIOCREngine(
                config=docai_cfg,
                payload_loader=lambda _req: (raw_bytes, f"image/{ext.lstrip('.')}" if ext != ".pdf" else "application/pdf"),
                client=self.client,
                settings=fake_settings,
            )
            req = PageProcessingRequest(
                edition_id=uuid.uuid4(),
                page_id=uuid.uuid4(),
                page_number=1,
                publication_code="benchmark",
                edition_code="pilot",
                publish_date=date(2026, 12, 14),
                original_asset_key=f"originals/bench/2026/12/14/pilot/{image_path.name}",
                original_sha256="0" * 64,
                rendered_image_key=None if ext == ".pdf" else f"pages/bench/2026/12/14/pilot/{image_path.name}",
                language=langs[0],
            )
            res = adapter.process_page(req)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return OCRExecutionResult(
                success=True,
                raw_text=res.extracted_text,
                normalized_text=normalize_nfc(res.extracted_text),
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=res.engine_version,
                    model_version=self.processor_version or "default",
                    languages=langs,
                    input_image_format=ext.lstrip(".").upper(),
                    runtime_ms=elapsed,
                    confidence_scale="engine_native_non_comparable",
                    mean_confidence=res.confidence,
                    line_count=len([ln for ln in res.extracted_text.splitlines() if ln.strip()]),
                    raw_metadata=res.diagnostics,
                ),
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return OCRExecutionResult(
                success=False,
                raw_text="",
                normalized_text="",
                diagnostics=EngineDiagnostics(
                    engine_name=self.engine_name,
                    engine_version=f"{self.location}:{self.processor_id}@{self.processor_version or 'default'}",
                    model_version=self.processor_version or "default",
                    languages=langs,
                    input_image_format=image_path.suffix.lstrip(".").upper() or "UNKNOWN",
                    runtime_ms=elapsed,
                ),
                error=f"{type(exc).__name__}: {exc}",
            )
