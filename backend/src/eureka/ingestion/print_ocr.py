"""Bounded Print Clipping OCR Intake & RBAC FastAPI Endpoint.

Supports `pytesseract` / `tesseract` (`mar+hin+eng`) with size and MIME bounds,
degrading gracefully when Tesseract binaries or Python packages are absent in
minimal deployments while preserving operator-supplied metadata and 36-district RBAC.
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import shutil
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Generator, List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from eureka.api.auth import TokenData, enforce_district_scope, require_roles
from eureka.core.celery_app import celery_app
from eureka.core.database import sync_db_context
from eureka.ingestion.district_tagger import (
    extract_district_codes_from_text,
    resolve_primary_district_code,
)
from eureka.models.enums import IngestionRunStatus, SourceLane, UserRole
from eureka.models.orm import Clipping, IngestionRun, RawEvent, SourceRegistry
from eureka.processor.multimodal_tasks import extract_print_ocr_task
from eureka.processor.onnx_muril import detect_text_language

logger = logging.getLogger(__name__)

MAX_OCR_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB upload/decode ceiling
MAX_OCR_IMAGE_PIXELS = 24_000_000       # Decompression-bomb pixel cap
DEFAULT_OCR_LANGS = "mar+hin+eng"
DEFAULT_REMOTE_OCR_TIMEOUT_SECONDS = 6.0
MAX_REMOTE_OCR_TIMEOUT_SECONDS = 8.0
_ORIG_OCR_APPLY_ASYNC = extract_print_ocr_task.apply_async
ALLOWED_IMAGE_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/tiff",
}

router = APIRouter(prefix="/api/v1/ingestion", tags=["Multi-Channel Ingestion"])


def get_db() -> Generator[Session, None, None]:
    """Yield a transactional sync DB session (easily overridable in tests)."""
    with sync_db_context() as session:
        yield session


@dataclass(frozen=True)
class OcrExtractionResult:
    """Structured outcome returned by bounded Tesseract OCR extraction."""

    ocr_available: bool
    ocr_status: str  # "ok", "unavailable", "empty"
    text: str
    language: Optional[str]
    district_codes: List[str]
    detail: Optional[str] = None


class PrintClippingRequest(BaseModel):
    """Payload for submitting a scanned print clipping and/or operator transcript."""

    headline: Optional[str] = Field(default=None, max_length=500)
    summary: Optional[str] = Field(default=None, max_length=15000)
    outlet: str = Field(default="Print Clipping Desk", min_length=1, max_length=255)
    district_code: Optional[str] = Field(default=None, max_length=16)
    source_url: Optional[str] = Field(default=None, max_length=1024)
    clipping_image_url: Optional[str] = Field(default=None, max_length=1024)
    image_base64: Optional[str] = Field(default=None, max_length=MAX_OCR_IMAGE_BYTES * 4 // 3 + 128)
    mime_type: str = Field(default="image/png", max_length=64)
    languages: str = Field(default=DEFAULT_OCR_LANGS, max_length=40)
    published_at: Optional[datetime] = Field(default=None)


class PrintOcrExtractor:
    """Bounded Tesseract (`mar+hin+eng`) extractor with clean graceful degradation."""

    def __init__(self, *, max_bytes: int = MAX_OCR_IMAGE_BYTES, max_pixels: int = MAX_OCR_IMAGE_PIXELS):
        self.max_bytes = max_bytes
        self.max_pixels = max_pixels

    @staticmethod
    def _import_ocr_libs():
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore

        return Image, pytesseract

    @staticmethod
    def _has_tesseract_binary() -> bool:
        return shutil.which("tesseract") is not None

    def validate_image_payload(self, image_bytes: bytes, *, mime_type: str) -> None:
        normalized_mime = (mime_type or "").split(";", 1)[0].strip().lower()
        if normalized_mime not in ALLOWED_IMAGE_MIME_TYPES:
            raise ValueError(
                f"Unsupported image MIME type '{mime_type}'. Allowed: {sorted(ALLOWED_IMAGE_MIME_TYPES)}"
            )
        if not image_bytes:
            raise ValueError("Image payload cannot be empty.")
        if len(image_bytes) > self.max_bytes:
            raise ValueError(
                f"Image payload ({len(image_bytes)} bytes) exceeds max allowed {self.max_bytes} bytes."
            )

    def extract_text(
        self,
        image_bytes: bytes,
        *,
        mime_type: str = "image/png",
        languages: str = DEFAULT_OCR_LANGS,
    ) -> OcrExtractionResult:
        """Run bounded OCR on image bytes, degrading cleanly if Tesseract is unavailable."""
        self.validate_image_payload(image_bytes, mime_type=mime_type)

        try:
            Image, pytesseract = self._import_ocr_libs()
        except ImportError as exc:
            logger.info("OCR libraries unavailable; degrading gracefully: %s", exc)
            return OcrExtractionResult(
                ocr_available=False,
                ocr_status="unavailable",
                text="",
                language=None,
                district_codes=[],
                detail="pytesseract/Pillow not installed; OCR skipped cleanly.",
            )

        if not self._has_tesseract_binary():
            logger.info("tesseract binary not found on PATH; degrading OCR gracefully.")
            return OcrExtractionResult(
                ocr_available=False,
                ocr_status="unavailable",
                text="",
                language=None,
                district_codes=[],
                detail="tesseract binary not found; OCR skipped cleanly.",
            )

        try:
            Image.MAX_IMAGE_PIXELS = self.max_pixels
            with Image.open(io.BytesIO(image_bytes)) as img:
                width, height = img.size
                if width * height > self.max_pixels:
                    raise ValueError(
                        f"Image pixel count ({width * height}) exceeds limit ({self.max_pixels})."
                    )
                extracted = pytesseract.image_to_string(img, lang=languages) or ""
        except ValueError:
            raise
        except Exception as exc:
            logger.warning("Tesseract execution unavailable/failed cleanly: %s", exc)
            return OcrExtractionResult(
                ocr_available=False,
                ocr_status="unavailable",
                text="",
                language=None,
                district_codes=[],
                detail=f"OCR execution degraded cleanly: {exc}",
            )

        cleaned = " ".join(extracted.split())
        if not cleaned:
            return OcrExtractionResult(
                ocr_available=True,
                ocr_status="empty",
                text="",
                language=None,
                district_codes=[],
                detail="OCR completed with no extractable text.",
            )

        lang = detect_text_language(cleaned)
        districts = extract_district_codes_from_text(cleaned)
        return OcrExtractionResult(
            ocr_available=True,
            ocr_status="ok",
            text=cleaned,
            language=lang,
            district_codes=districts,
        )


def _get_or_create_print_source(session: Session) -> SourceRegistry:
    source_name = "DGIPR Print Clipping OCR Intake"
    existing = session.execute(
        select(SourceRegistry).where(SourceRegistry.name == source_name)
    ).scalar_one_or_none()
    if existing:
        return existing

    src = SourceRegistry(
        id=uuid.uuid4(),
        name=source_name,
        lane=SourceLane.LANE_3_SCRAPE_WEB,
        base_url="internal://dgipr/print-clipping",
        config_json={"feed_type": "print_ocr"},
        is_active=True,
        poll_interval_sec=300,
    )
    session.add(src)
    session.flush()
    return src


def _is_broker_reachable(broker_url: Optional[str], timeout: float = 0.25) -> bool:
    """Fast TCP probe so degraded fallback avoids Celery broker retry waits when Redis is offline."""
    parsed = urlparse(broker_url or "")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 6379
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _resolve_remote_ocr_timeout(explicit_timeout: Optional[float] = None) -> float:
    raw = explicit_timeout
    if raw is None:
        env_val = os.getenv("PRINT_OCR_CELERY_TIMEOUT_SECONDS", "").strip()
        if env_val:
            try:
                raw = float(env_val)
            except ValueError:
                raw = DEFAULT_REMOTE_OCR_TIMEOUT_SECONDS
        else:
            raw = DEFAULT_REMOTE_OCR_TIMEOUT_SECONDS
    return min(max(float(raw), 0.1), MAX_REMOTE_OCR_TIMEOUT_SECONDS)


def _extract_ocr_via_ml_worker(
    image_bytes: bytes,
    *,
    mime_type: str,
    languages: str,
    timeout_seconds: Optional[float] = None,
) -> Optional[OcrExtractionResult]:
    """Delegate Tesseract OCR to the Celery ml_inference queue with a bounded timeout."""
    is_mocked = extract_print_ocr_task.apply_async != _ORIG_OCR_APPLY_ASYNC
    is_eager = bool(getattr(celery_app.conf, "task_always_eager", False))
    if not is_mocked and not is_eager:
        if not _is_broker_reachable(getattr(celery_app.conf, "broker_url", None)):
            logger.info("Celery broker unreachable; skipping remote OCR delegation cleanly.")
            return None

    bounded_timeout = _resolve_remote_ocr_timeout(timeout_seconds)
    encoded = base64.b64encode(image_bytes).decode("ascii")
    try:
        async_res = extract_print_ocr_task.apply_async(
            kwargs={
                "image_base64": encoded,
                "mime_type": mime_type,
                "languages": languages,
            },
            queue="ml_inference",
            retry=False,
        )
        payload = async_res.get(timeout=bounded_timeout)
    except Exception as exc:
        logger.warning(
            "Remote ml_inference OCR timed out or failed cleanly (<=%.1fs): %s",
            bounded_timeout,
            exc,
        )
        return None

    if not isinstance(payload, dict):
        logger.warning("Remote ml_inference OCR returned invalid payload type: %s", type(payload).__name__)
        return None

    ocr_available = bool(payload.get("ocr_available"))
    ocr_status = str(payload.get("ocr_status") or ("ok" if ocr_available and payload.get("text") else "unavailable"))
    text = " ".join(str(payload.get("text") or "").split())
    if ocr_status == "ok" and not text:
        ocr_status = "empty"

    return OcrExtractionResult(
        ocr_available=ocr_available,
        ocr_status=ocr_status,
        text=text,
        language=payload.get("language") or (detect_text_language(text) if text else None),
        district_codes=list(payload.get("district_codes") or (extract_district_codes_from_text(text) if text else [])),
        detail=payload.get("detail"),
    )


def ingest_print_clipping(
    session: Session,
    *,
    district_code: str,
    outlet: str,
    headline: Optional[str] = None,
    summary: Optional[str] = None,
    image_bytes: Optional[bytes] = None,
    mime_type: str = "image/png",
    languages: str = DEFAULT_OCR_LANGS,
    source_url: Optional[str] = None,
    clipping_image_url: Optional[str] = None,
    published_at: Optional[datetime] = None,
    submitted_by: str = "system",
    extractor: Optional[PrintOcrExtractor] = None,
    dispatch_pipeline: bool = True,
    use_remote_ocr: bool = True,
    ocr_timeout_seconds: Optional[float] = None,
) -> Dict[str, Any]:
    """Extract optional OCR text (locally or via ml_inference), persist Clipping + RawEvent, and trigger IRF/sentiment."""
    ocr_tool = extractor or PrintOcrExtractor()
    ocr_res = OcrExtractionResult(
        ocr_available=False,
        ocr_status="skipped",
        text="",
        language=None,
        district_codes=[],
        detail=None,
    )
    if image_bytes is not None:
        ocr_tool.validate_image_payload(image_bytes, mime_type=mime_type)
        ocr_res = ocr_tool.extract_text(image_bytes, mime_type=mime_type, languages=languages)
        if not ocr_res.ocr_available and use_remote_ocr:
            remote_res = _extract_ocr_via_ml_worker(
                image_bytes,
                mime_type=mime_type,
                languages=languages,
                timeout_seconds=ocr_timeout_seconds,
            )
            if remote_res is not None:
                ocr_res = remote_res

    combined_parts = [p.strip() for p in (headline, summary, ocr_res.text) if p and p.strip()]
    if not combined_parts:
        raise ValueError(
            ocr_res.detail or "Clipping intake requires extracted OCR text, headline, or summary."
        )

    full_text = "\n\n".join(combined_parts)
    resolved_headline = (headline or combined_parts[0])[:500]
    resolved_summary = summary or ocr_res.text or resolved_headline
    detected_lang = ocr_res.language or detect_text_language(full_text)
    district_codes = extract_district_codes_from_text(full_text, fallback_code=district_code)
    if district_code not in district_codes:
        district_codes.insert(0, district_code)

    now = datetime.now(timezone.utc)
    pub_ts = published_at or now
    clipping_id = f"CLP-{uuid.uuid4().hex[:12].upper()}"
    provenance = "print_clipping_ocr" if ocr_res.ocr_status == "ok" else "print_clipping_degraded"

    clipping = Clipping(
        id=clipping_id,
        district_code=district_code,
        headline=resolved_headline,
        outlet=outlet,
        language=detected_lang,
        published_at=pub_ts,
        source_url=source_url or f"internal://print-clipping/{clipping_id}",
        clipping_image_url=clipping_image_url,
        summary=resolved_summary,
        provenance=provenance,
        created_at=now,
    )
    session.add(clipping)

    source = _get_or_create_print_source(session)
    run = IngestionRun(
        id=uuid.uuid4(),
        source_id=source.id,
        status=IngestionRunStatus.COMPLETED,
        items_ingested=1,
        errors_count=0,
        started_at=now,
        completed_at=now,
    )
    session.add(run)
    session.flush()

    payload_hash = hashlib.sha256(
        f"{clipping_id}|{district_code}|{resolved_headline}|{resolved_summary}".encode("utf-8")
    ).hexdigest()
    raw_event = RawEvent(
        id=uuid.uuid4(),
        ingestion_run_id=run.id,
        source_id=source.id,
        lane=SourceLane.LANE_3_SCRAPE_WEB,
        payload_hash=payload_hash,
        raw_content=full_text,
        raw_metadata={
            "ingested_via": "print_ocr",
            "clipping_id": clipping_id,
            "title": resolved_headline,
            "outlet": outlet,
            "url": clipping.source_url,
            "language": detected_lang,
            "district_code": district_code,
            "district_codes": district_codes,
            "ocr_status": ocr_res.ocr_status,
            "submitted_by": submitted_by,
        },
        ingested_at=now,
    )
    session.add(raw_event)
    session.flush()
    raw_event_id = str(raw_event.id)
    session.commit()

    dispatched = False
    if dispatch_pipeline:
        try:
            from eureka.irf_binding.binding_tasks import normalize_and_bind_task

            normalize_and_bind_task.delay(raw_event_id)
            dispatched = True
        except Exception as exc:
            logger.warning("Print clipping downstream IRF dispatch failed: %s", exc)

    return {
        "status": "ingested",
        "clipping_id": clipping_id,
        "raw_event_id": raw_event_id,
        "district_code": district_code,
        "district_codes": district_codes,
        "language": detected_lang,
        "text": ocr_res.text,
        "provenance": provenance,
        "ocr": {
            "available": ocr_res.ocr_available,
            "status": ocr_res.ocr_status,
            "text": ocr_res.text,
            "detail": ocr_res.detail,
        },
        "dispatched": dispatched,
    }


@router.post("/print-clipping")
def submit_print_clipping(
    payload: PrintClippingRequest,
    db: Session = Depends(get_db),
    user: TokenData = Depends(
        require_roles(
            [
                UserRole.DG_STATE_ADMIN,
                UserRole.DIVISION_HEAD,
                UserRole.DISTRICT_COLLECTOR,
                UserRole.DIO_DESK,
            ]
        )
    ),
) -> Dict[str, Any]:
    """Ingest a print clipping with bounded Tesseract OCR and strict RBAC district enforcement."""
    image_bytes: Optional[bytes] = None
    if payload.image_base64:
        raw_b64 = payload.image_base64.split(",", 1)[-1].strip()
        try:
            image_bytes = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid base64-encoded image payload.",
            ) from exc

    # Resolve target district from explicit field, text clues, or district officer scope
    candidate_district = payload.district_code
    if not candidate_district:
        hint_text = " ".join(p for p in (payload.headline, payload.summary) if p)
        candidate_district = resolve_primary_district_code(
            hint_text,
            fallback_code=user.district_code,
        )
    if not candidate_district:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="district_code is required when not inferable from clipping metadata or user scope.",
        )

    scoped_district = enforce_district_scope(user, candidate_district)

    if payload.source_url and not payload.source_url.lower().startswith(("http://", "https://")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="source_url must use http:// or https://.",
        )

    try:
        return ingest_print_clipping(
            db,
            district_code=scoped_district,
            outlet=payload.outlet,
            headline=payload.headline,
            summary=payload.summary,
            image_bytes=image_bytes,
            mime_type=payload.mime_type,
            languages=payload.languages,
            source_url=payload.source_url,
            clipping_image_url=payload.clipping_image_url,
            published_at=payload.published_at,
            submitted_by=user.username,
            dispatch_pipeline=True,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
