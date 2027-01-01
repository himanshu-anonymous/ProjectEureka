"""Google Cloud Document AI Enterprise OCR adapter behind BaseOCREngine (Phase 4B).

Security & Authorization Boundaries:
- Disabled by default (`NEWSPAPER_OCR_EXTERNAL_ENABLED=False`). External cloud requests fail
  closed unless pipeline, external opt-in flag, region/processor config, and credentials are valid.
- Never stores credentials or service-account JSON in repository files (uses standard GCP ADC).
- Never logs full OCR text or credential values.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from eureka.core.config import Settings, get_settings
from eureka.newspaper.enums import NewspaperExtractionMethod
from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    OCRPageResult,
    OCRProcessingError,
    PageProcessingRequest,
    RetryableOCRError,
    normalize_ocr_result,
)
from eureka.newspaper.storage import AssetNotFoundError, LocalNewspaperStorage, StorageIntegrityError

logger = logging.getLogger("eureka.newspaper.ocr.document_ai")

EXTENSION_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
}


class DocumentAIClientProtocol(Protocol):
    """Minimal protocol satisfied by `google.cloud.documentai_v1.DocumentProcessorServiceClient`."""

    def get_processor(self, request: Any, timeout: Optional[float] = None) -> Any:
        ...

    def get_processor_version(self, request: Any, timeout: Optional[float] = None) -> Any:
        ...

    def process_document(self, request: Any, timeout: Optional[float] = None) -> Any:
        ...


@dataclass(frozen=True)
class DocumentAIConfig:
    """Validated explicit regional configuration for Google Document AI Enterprise OCR."""

    project_id: str
    location: str
    processor_id: str
    processor_version: Optional[str] = None
    timeout_seconds: float = 60.0
    external_enabled: bool = False

    @property
    def processor_resource_name(self) -> str:
        base = f"projects/{self.project_id}/locations/{self.location}/processors/{self.processor_id}"
        if self.processor_version:
            return f"{base}/processorVersions/{self.processor_version}"
        return base

    @property
    def base_processor_name(self) -> str:
        return f"projects/{self.project_id}/locations/{self.location}/processors/{self.processor_id}"

    @property
    def api_endpoint(self) -> str:
        return f"{self.location}-documentai.googleapis.com"

    @classmethod
    def from_settings(cls, settings: Optional[Settings] = None) -> "DocumentAIConfig":
        cfg = settings or get_settings()
        project = (cfg.GCP_PROJECT_ID or "").strip()
        location = (cfg.DOCUMENT_AI_LOCATION or "").strip()
        processor_id = (cfg.DOCUMENT_AI_PROCESSOR_ID or "").strip()
        version = (cfg.DOCUMENT_AI_PROCESSOR_VERSION or "").strip() or None
        if not project or not location or not processor_id:
            raise NonRetryableOCRError(
                "Document AI requires GCP_PROJECT_ID, DOCUMENT_AI_LOCATION, and DOCUMENT_AI_PROCESSOR_ID.",
                error_code="DOCAI_CONFIG_INCOMPLETE",
            )
        return cls(
            project_id=project,
            location=location,
            processor_id=processor_id,
            processor_version=version,
            timeout_seconds=float(cfg.DOCUMENT_AI_TIMEOUT_SECONDS),
            external_enabled=bool(cfg.NEWSPAPER_OCR_EXTERNAL_ENABLED),
        )


def infer_mime_type(asset_key: str) -> str:
    lower = (asset_key or "").lower()
    for ext, mime in EXTENSION_MIME_TYPES.items():
        if lower.endswith(ext):
            return mime
    raise NonRetryableOCRError(
        f"Unsupported Newspaper asset extension for Document AI: {asset_key!r}",
        error_code="DOCAI_UNSUPPORTED_MIME",
    )


def map_document_ai_error(exc: Exception) -> OCRProcessingError:
    """Classify Google Document AI / RPC exceptions into retryable vs permanent errors."""
    if isinstance(exc, OCRProcessingError):
        return exc

    cls_name = type(exc).__name__
    msg = str(exc)
    lower_msg = msg.lower()

    if isinstance(exc, TimeoutError) or cls_name in ("DeadlineExceeded", "RetryError", "ReadTimeout", "ConnectTimeout"):
        return RetryableOCRError(
            f"Document AI request timed out ({cls_name}): {msg}",
            error_code="DOCAI_TIMEOUT",
        )
    if cls_name in ("ServiceUnavailable", "InternalServerError", "Aborted", "Unknown"):
        return RetryableOCRError(
            f"Document AI transient service error ({cls_name}): {msg}",
            error_code="DOCAI_SERVICE_UNAVAILABLE",
        )
    if cls_name in ("ResourceExhausted", "TooManyRequests") or "quota" in lower_msg or "429" in lower_msg:
        return RetryableOCRError(
            f"Document AI quota/rate limit exceeded ({cls_name}): {msg}",
            error_code="DOCAI_RATE_LIMITED",
            retry_after_seconds=30,
        )
    if cls_name in ("Unauthenticated", "DefaultCredentialsError", "RefreshError") or "credential" in lower_msg:
        return NonRetryableOCRError(
            f"Document AI authentication failed ({cls_name}); verify ADC runtime permissions.",
            error_code="DOCAI_AUTH_FAILED",
        )
    if cls_name == "PermissionDenied":
        return NonRetryableOCRError(
            f"Document AI permission denied ({cls_name}): {msg}",
            error_code="DOCAI_PERMISSION_DENIED",
        )
    if cls_name in ("NotFound", "InvalidArgument", "FailedPrecondition", "OutOfRange"):
        return NonRetryableOCRError(
            f"Document AI rejected request ({cls_name}): {msg}",
            error_code=f"DOCAI_{cls_name.upper()}",
        )
    return NonRetryableOCRError(
        f"Document AI unmapped error ({cls_name}): {msg}",
        error_code="DOCAI_ERROR",
    )


def extract_ordered_text_and_confidence(document: Any) -> Tuple[str, Optional[float], int]:
    """Extract text strictly in Document AI API anchor/page order alongside optional confidence."""
    full_text = str(getattr(document, "text", "") or "")
    pages = list(getattr(document, "pages", None) or [])

    if not pages:
        return full_text, None, 0

    segments_out: List[str] = []
    confidences: List[float] = []

    for page in pages:
        layout = getattr(page, "layout", None)
        anchor = getattr(layout, "text_anchor", None) if layout is not None else None
        text_segments = list(getattr(anchor, "text_segments", None) or []) if anchor is not None else []
        if text_segments and full_text:
            for seg in text_segments:
                start_idx = int(getattr(seg, "start_index", 0) or 0)
                end_idx = int(getattr(seg, "end_index", 0) or 0)
                if 0 <= start_idx < end_idx <= len(full_text):
                    segments_out.append(full_text[start_idx:end_idx])
        if layout is not None:
            conf = getattr(layout, "confidence", None)
            if isinstance(conf, (int, float)) and 0.0 <= float(conf) <= 1.0:
                confidences.append(float(conf))

        # Collect token-level confidences only if page layout lacked aggregate confidence
        if not confidences:
            for token in list(getattr(page, "tokens", None) or []):
                t_layout = getattr(token, "layout", None)
                t_conf = getattr(t_layout, "confidence", None) if t_layout is not None else None
                if isinstance(t_conf, (int, float)) and 0.0 <= float(t_conf) <= 1.0:
                    confidences.append(float(t_conf))

    ordered_text = "".join(segments_out) if segments_out else full_text
    mean_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
    return ordered_text, mean_conf, len(pages)


class DocumentAIOCREngine(BaseOCREngine):
    """Google Cloud Document AI Enterprise Document OCR adapter behind BaseOCREngine."""

    engine_name = "google_document_ai"
    default_extraction_method = NewspaperExtractionMethod.OCR

    def __init__(
        self,
        *,
        config: DocumentAIConfig,
        storage: Optional[LocalNewspaperStorage] = None,
        payload_loader: Optional[Callable[[PageProcessingRequest], Tuple[bytes, str]]] = None,
        client: Optional[DocumentAIClientProtocol] = None,
        settings: Optional[Settings] = None,
    ) -> None:
        self.config = config
        self.engine_version = (
            f"{config.location}:{config.processor_id}@{config.processor_version or 'default'}"
        )
        self.storage = storage
        self.payload_loader = payload_loader
        self._client = client
        self._settings = settings
        self._processor_verified = False

    def _require_external_authorized(self) -> None:
        cfg = self._settings or get_settings()
        if not cfg.NEWSPAPER_PIPELINE_ENABLED:
            raise NonRetryableOCRError(
                "Newspaper pipeline is disabled (NEWSPAPER_PIPELINE_ENABLED=false).",
                error_code="PIPELINE_DISABLED",
            )
        if not self.config.external_enabled:
            raise NonRetryableOCRError(
                "External cloud OCR is disabled (NEWSPAPER_OCR_EXTERNAL_ENABLED=false). "
                "Explicit authorization and opt-in flag are required before sending content to Google Cloud.",
                error_code="EXTERNAL_OCR_DISABLED",
            )

    def _get_client(self) -> DocumentAIClientProtocol:
        if self._client is not None:
            return self._client
        try:
            from google.api_core.client_options import ClientOptions
            from google.cloud import documentai_v1 as documentai
        except ImportError as exc:
            raise NonRetryableOCRError(
                "google-cloud-documentai is not installed; install backend/requirements-newspaper-worker.txt in worker.",
                error_code="DOCAI_CLIENT_MISSING",
            ) from exc

        try:
            opts = ClientOptions(api_endpoint=self.config.api_endpoint)
            self._client = documentai.DocumentProcessorServiceClient(client_options=opts)
            return self._client
        except Exception as exc:
            raise map_document_ai_error(exc) from exc

    def verify_processor_available(self) -> None:
        """Verify that the configured processor / version exists cleanly in the target region."""
        self._require_external_authorized()
        if self._processor_verified:
            return
        client = self._get_client()
        try:
            if self.config.processor_version:
                proc_ver = client.get_processor_version(
                    request={"name": self.config.processor_resource_name},
                    timeout=self.config.timeout_seconds,
                )
                state = getattr(proc_ver, "state", None)
                state_name = getattr(state, "name", str(state or "")).upper()
                if state_name and state_name not in ("DEPLOYED", "ENABLED", "ACTIVE", "1"):
                    raise NonRetryableOCRError(
                        f"Document AI processor version '{self.config.processor_resource_name}' is not active (state={state_name}).",
                        error_code="DOCAI_PROCESSOR_NOT_DEPLOYED",
                    )
            else:
                proc = client.get_processor(
                    request={"name": self.config.base_processor_name},
                    timeout=self.config.timeout_seconds,
                )
                state = getattr(proc, "state", None)
                state_name = getattr(state, "name", str(state or "")).upper()
                if state_name and state_name not in ("ENABLED", "1"):
                    raise NonRetryableOCRError(
                        f"Document AI processor '{self.config.base_processor_name}' is disabled (state={state_name}).",
                        error_code="DOCAI_PROCESSOR_DISABLED",
                    )
            self._processor_verified = True
        except Exception as exc:
            raise map_document_ai_error(exc) from exc

    def _load_page_payload(self, request: PageProcessingRequest) -> Tuple[bytes, str]:
        if self.payload_loader is not None:
            return self.payload_loader(request)
        if self.storage is None:
            raise NonRetryableOCRError(
                "DocumentAIOCREngine requires LocalNewspaperStorage or payload_loader to read asset bytes.",
                error_code="DOCAI_NO_STORAGE",
            )
        try:
            if request.rendered_image_key:
                raw = self.storage.read_bytes(
                    request.rendered_image_key,
                    expected_sha256=request.rendered_image_sha256,
                )
                return raw, infer_mime_type(request.rendered_image_key)

            raw = self.storage.read_bytes(
                request.original_asset_key,
                expected_sha256=request.original_sha256,
            )
            return raw, infer_mime_type(request.original_asset_key)
        except (AssetNotFoundError, StorageIntegrityError) as exc:
            raise NonRetryableOCRError(str(exc), error_code="DOCAI_ASSET_INTEGRITY_ERROR") from exc

    def _build_process_request(self, raw_bytes: bytes, mime_type: str, page_request: PageProcessingRequest) -> Any:
        lang = (page_request.language or "mr").strip()
        try:
            from google.cloud import documentai_v1 as documentai
        except ImportError:
            # Clean dictionary structure accepted identically by mocked DocumentAI clients
            proc_opts: Dict[str, Any] = {
                "ocr_config": {"hints": {"language_hints": [lang]}},
            }
            if mime_type == "application/pdf":
                proc_opts["individual_page_selector"] = {"pages": [page_request.page_number]}
            return {
                "name": self.config.processor_resource_name,
                "raw_document": {"content": raw_bytes, "mime_type": mime_type},
                "process_options": proc_opts,
            }

        raw_doc = documentai.RawDocument(content=raw_bytes, mime_type=mime_type)
        ocr_cfg = documentai.OcrConfig(hints=documentai.OcrConfig.Hints(language_hints=[lang]))
        if mime_type == "application/pdf":
            proc_options = documentai.ProcessOptions(
                individual_page_selector=documentai.ProcessOptions.IndividualPageSelector(
                    pages=[page_request.page_number]
                ),
                ocr_config=ocr_cfg,
            )
        else:
            proc_options = documentai.ProcessOptions(ocr_config=ocr_cfg)
        return documentai.ProcessRequest(
            name=self.config.processor_resource_name,
            raw_document=raw_doc,
            process_options=proc_options,
        )

    def process_page(self, request: PageProcessingRequest) -> OCRPageResult:
        """Verify authorization & processor availability, execute online Document AI OCR, and normalize."""
        self.verify_processor_available()
        raw_bytes, mime_type = self._load_page_payload(request)
        proc_request = self._build_process_request(raw_bytes, mime_type, request)
        client = self._get_client()

        logger.info(
            "Dispatching page %s (edition=%s) to Document AI processor=%s region=%s mime=%s",
            request.page_number,
            request.edition_id,
            self.config.processor_id,
            self.config.location,
            mime_type,
        )
        try:
            response = client.process_document(request=proc_request, timeout=self.config.timeout_seconds)
        except Exception as exc:
            raise map_document_ai_error(exc) from exc

        document = getattr(response, "document", response)
        ordered_text, mean_conf, pages_returned = extract_ordered_text_and_confidence(document)
        return normalize_ocr_result(
            OCRPageResult(
                engine_name=self.engine_name,
                engine_version=self.engine_version,
                extraction_method=NewspaperExtractionMethod.OCR,
                extracted_text=ordered_text,
                confidence=mean_conf,
                diagnostics={
                    "is_mock": False,
                    "location": self.config.location,
                    "processor_id": self.config.processor_id,
                    "processor_version": self.config.processor_version,
                    "page_number": request.page_number,
                    "mime_type": mime_type,
                    "pages_returned": pages_returned,
                },
            )
        )
