"""Isolated Celery tasks for Newspaper outbox dispatch, page processing, lease recovery, and opt-in SFTP pull.

Runs strictly on the dedicated `newspaper_ocr` queue. Preserves lazy loading of heavy OCR/PDF/SFTP
libraries and keeps automatic external SFTP polling disabled by default (`NEWSPAPER_SFTP_ENABLED=false`).
Never imports QUAD ingestion, IRF binding, or Neo4j `outbox_events`.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import socket
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app, NEWSPAPER_CONTROL_QUEUE
from eureka.core.config import Settings, get_settings
from eureka.core.database import sync_db_context
from eureka.newspaper.hardware_resources import AdaptiveResourcePause, pressure_reason, probe_hardware
from eureka.newspaper.ocr.base import BaseOCREngine, NonRetryableOCRError
from eureka.newspaper.ocr.document_ai import DocumentAIConfig, DocumentAIOCREngine
from eureka.newspaper.ocr.mock import DeterministicMockOCREngine
from eureka.newspaper.ocr.paddle_gpu import PaddleInferenceResult, PaddleOCRGPUConfig, PaddleOCRGPUEngine
from eureka.newspaper.pdf_text import NativePDFTextExtractor
from eureka.newspaper.processing import (
    BoundedLeaseRenewer,
    NewspaperOutboxDispatcher,
    NewspaperPageProcessor,
    RENDER_WORKER_PREFIX,
    RECONSTRUCTION_WORKER_PREFIX,
    StaleClaimError,
    recover_expired_leases_and_dispatches,
)
from eureka.newspaper.rendering import (
    NewspaperPageRenderer,
    PDFRenderConfig,
    RenderedPageAsset,
    StaleRenderClaimError,
    generate_and_store_page_preview,
)
from eureka.newspaper.services import NewspaperAcquisitionService
from eureka.newspaper.sftp_adapter import (
    SFTPConnectionConfig,
    SFTPTransportProtocol,
    poll_sftp_feed,
)
from eureka.newspaper.storage import LocalNewspaperStorage

logger = logging.getLogger("eureka.newspaper.tasks")

SessionContextFactory = Callable[[], AbstractContextManager[Session]]

_MAX_CACHED_OCR_ENGINES = 4
_MAX_RECONSTRUCTION_PAYLOAD_BYTES = 8 * 1024 * 1024
_OCR_ENGINE_CACHE_LOCK = threading.Lock()
_OCR_ENGINE_CACHE: "OrderedDict[Tuple[Any, ...], BaseOCREngine]" = OrderedDict()


def clear_ocr_engine_cache() -> int:
    """Clear worker-process cached OCR engine instances and return the number evicted."""
    with _OCR_ENGINE_CACHE_LOCK:
        count = len(_OCR_ENGINE_CACHE)
        _OCR_ENGINE_CACHE.clear()
        return count


def get_ocr_engine_cache_size() -> int:
    """Return the number of cached OCR engine instances held by the current worker process."""
    with _OCR_ENGINE_CACHE_LOCK:
        return len(_OCR_ENGINE_CACHE)


def _storage_cache_key(storage: Optional[LocalNewspaperStorage]) -> Optional[str]:
    if storage is None:
        return None
    return str(Path(storage.root_dir).resolve())


def _validate_worker_role_for_engine(settings: Settings, engine_id: str) -> None:
    """Enforce fail-closed compatibility for worker role, environment, and OCR engine."""
    is_prod = str(getattr(settings, "ENVIRONMENT", "") or "").strip().lower() == "production"
    if engine_id in ("mock", "deterministic_mock_ocr") and is_prod and settings.NEWSPAPER_PIPELINE_ENABLED:
        raise NonRetryableOCRError(
            "Mock OCR engine is forbidden in ENVIRONMENT=production while NEWSPAPER_PIPELINE_ENABLED=true.",
            error_code="WORKER_MOCK_FORBIDDEN_IN_PRODUCTION",
        )
    raw_role = settings.NEWSPAPER_WORKER_ROLE
    if raw_role is None or not str(raw_role).strip():
        return
    role = str(raw_role).strip().lower()
    if role not in ("non_gpu", "gpu"):
        raise NonRetryableOCRError(
            f"Unsupported NEWSPAPER_WORKER_ROLE={raw_role!r}; expected 'non_gpu' or 'gpu'.",
            error_code="WORKER_ROLE_INVALID",
        )
    if engine_id in ("mock", "deterministic_mock_ocr"):
        if role == "gpu" and settings.NEWSPAPER_PIPELINE_ENABLED:
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=gpu refuses mock extraction while NEWSPAPER_PIPELINE_ENABLED=true.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )
    elif engine_id in ("paddleocr_gpu", "paddle_gpu", "paddleocr"):
        if role == "non_gpu":
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=non_gpu cannot run NEWSPAPER_OCR_ENGINE=paddleocr_gpu.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )
    elif engine_id in ("document_ai", "google_document_ai"):
        if role == "gpu":
            raise NonRetryableOCRError(
                "NEWSPAPER_WORKER_ROLE=gpu cannot run NEWSPAPER_OCR_ENGINE=document_ai.",
                error_code="WORKER_ROLE_ENGINE_MISMATCH",
            )


def validate_worker_startup_configuration(settings: Settings) -> str:
    """Validate full worker startup compatibility matrix without initializing heavy OCR models.

    Returns the canonical engine identifier when valid; raises NonRetryableOCRError or ValueError
    on incompatible role/engine/environment combinations.
    """
    engine_id = (settings.NEWSPAPER_OCR_ENGINE or "mock").strip().lower()
    canon_map = {
        "mock": "mock",
        "deterministic_mock_ocr": "mock",
        "paddleocr_gpu": "paddleocr_gpu",
        "paddle_gpu": "paddleocr_gpu",
        "paddleocr": "paddleocr_gpu",
        "document_ai": "document_ai",
        "google_document_ai": "document_ai",
    }
    canon = canon_map.get(engine_id)
    if canon is None:
        raise NonRetryableOCRError(
            f"Unsupported NEWSPAPER_OCR_ENGINE={engine_id!r}. Supported values: 'mock', 'paddleocr_gpu', 'document_ai'.",
            error_code="UNSUPPORTED_OCR_ENGINE",
        )
    _validate_worker_role_for_engine(settings, canon)
    if canon == "document_ai" and settings.NEWSPAPER_PIPELINE_ENABLED and not settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
        raise NonRetryableOCRError(
            "NEWSPAPER_OCR_ENGINE='document_ai' requires NEWSPAPER_OCR_EXTERNAL_ENABLED=true when pipeline is enabled.",
            error_code="EXTERNAL_OCR_DISABLED",
        )
    return canon


def _resolve_ocr_engine(
    settings: Settings,
    storage: Optional[LocalNewspaperStorage] = None,
    *,
    use_cache: bool = True,
) -> BaseOCREngine:
    engine_id = (settings.NEWSPAPER_OCR_ENGINE or "mock").strip().lower()
    _validate_worker_role_for_engine(settings, engine_id)
    if engine_id in ("mock", "deterministic_mock_ocr"):
        return DeterministicMockOCREngine()
    if engine_id in ("paddleocr_gpu", "paddle_gpu", "paddleocr"):
        paddle_cfg = PaddleOCRGPUConfig.from_settings(settings)
        storage_key = _storage_cache_key(storage)
        evidence_key = (
            str(Path(paddle_cfg.evidence_dir).resolve()) if paddle_cfg.evidence_dir is not None else None
        )
        cache_key: Tuple[Any, ...] = (
            os.getpid(),
            "paddleocr_gpu",
            paddle_cfg.det_model_name,
            paddle_cfg.rec_model_name,
            paddle_cfg.lang,
            paddle_cfg.ocr_version,
            paddle_cfg.device,
            paddle_cfg.max_candidates,
            paddle_cfg.tiling_enabled,
            paddle_cfg.tile_trigger_max_side_px,
            paddle_cfg.tile_max_width_px,
            paddle_cfg.tile_max_height_px,
            paddle_cfg.tile_overlap_x_px,
            paddle_cfg.tile_overlap_y_px,
            paddle_cfg.max_tiles_per_page,
            paddle_cfg.tile_batch_size,
            paddle_cfg.recognition_batch_size,
            paddle_cfg.save_extraction_evidence,
            evidence_key,
            paddle_cfg.compatible_paddle_prefix,
            paddle_cfg.compatible_paddleocr_prefix,
            paddle_cfg.compatible_paddlex_prefix,
            storage_key,
        )
        if not use_cache:
            return PaddleOCRGPUEngine(config=paddle_cfg, storage=storage, settings=settings)
        with _OCR_ENGINE_CACHE_LOCK:
            cached = _OCR_ENGINE_CACHE.get(cache_key)
            if cached is not None:
                _OCR_ENGINE_CACHE.move_to_end(cache_key)
                return cached
            engine = PaddleOCRGPUEngine(config=paddle_cfg, storage=storage, settings=settings)
            _OCR_ENGINE_CACHE[cache_key] = engine
            while len(_OCR_ENGINE_CACHE) > _MAX_CACHED_OCR_ENGINES:
                _OCR_ENGINE_CACHE.popitem(last=False)
            return engine
    if engine_id in ("document_ai", "google_document_ai"):
        if not settings.NEWSPAPER_OCR_EXTERNAL_ENABLED:
            raise NonRetryableOCRError(
                "NEWSPAPER_OCR_ENGINE='document_ai' requires NEWSPAPER_OCR_EXTERNAL_ENABLED=true.",
                error_code="EXTERNAL_OCR_DISABLED",
            )
        docai_cfg = DocumentAIConfig.from_settings(settings)
        storage_key = _storage_cache_key(storage)
        docai_cache_key: Tuple[Any, ...] = (os.getpid(), "document_ai", docai_cfg, storage_key)
        if not use_cache:
            return DocumentAIOCREngine(config=docai_cfg, storage=storage, settings=settings)
        with _OCR_ENGINE_CACHE_LOCK:
            cached = _OCR_ENGINE_CACHE.get(docai_cache_key)
            if cached is not None:
                _OCR_ENGINE_CACHE.move_to_end(docai_cache_key)
                return cached
            docai_engine = DocumentAIOCREngine(config=docai_cfg, storage=storage, settings=settings)
            _OCR_ENGINE_CACHE[docai_cache_key] = docai_engine
            while len(_OCR_ENGINE_CACHE) > _MAX_CACHED_OCR_ENGINES:
                _OCR_ENGINE_CACHE.popitem(last=False)
            return docai_engine
    raise RuntimeError(
        f"Unsupported NEWSPAPER_OCR_ENGINE={engine_id!r}. Supported values: 'mock', 'paddleocr_gpu', 'document_ai'."
    )


def _resolve_pdf_extractor(settings: Settings) -> Optional[NativePDFTextExtractor]:
    if not settings.NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED:
        return None
    if importlib.util.find_spec("pypdfium2") is None:
        return None
    return NativePDFTextExtractor()


def _resolve_page_renderer(settings: Settings) -> Optional[NewspaperPageRenderer]:
    if not settings.NEWSPAPER_PDF_RENDER_ENABLED:
        return None
    if importlib.util.find_spec("pypdfium2") is None or importlib.util.find_spec("PIL") is None:
        return None
    return NewspaperPageRenderer(config=PDFRenderConfig.from_settings(settings), settings=settings)


def _celery_page_publisher(job, task_id: str) -> str:
    async_res = process_newspaper_page_task.apply_async(
        kwargs={"page_id": str(job.page_id), "job_id": str(job.id)},
        task_id=task_id,
        queue="newspaper_ocr",
    )
    return str(async_res.id)


@celery_app.task(name="eureka.newspaper.tasks.dispatch_newspaper_outbox_task", queue=NEWSPAPER_CONTROL_QUEUE)
def dispatch_newspaper_outbox_task(
    batch_size: Optional[int] = None,
    *,
    session_factory: SessionContextFactory = sync_db_context,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Poll `newspaper_job_outbox` and publish pending page jobs strictly to `newspaper_ocr`."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "dispatched": 0}

    if cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        reason = pressure_reason(probe_hardware(), stage="dispatch")
        if reason:
            return {"status": "resource_wait", "reason": reason, "dispatched": 0}
    dispatcher = NewspaperOutboxDispatcher()
    with session_factory() as session:
        summary = dispatcher.dispatch_pending_jobs(
            session,
            publisher=_celery_page_publisher,
            settings=cfg,
            batch_size=batch_size,
        )
    return {
        "status": "ok",
        "claimed": summary.claimed_jobs,
        "dispatched": summary.dispatched_jobs,
        "reconciled": summary.reconciled_jobs,
        "deferred": summary.deferred_jobs,
        "requeued_with_backoff": summary.requeued_with_backoff,
        "failed": summary.failed_jobs,
        "task_ids": list(summary.task_ids),
    }


@celery_app.task(name="eureka.newspaper.tasks.prepare_newspaper_page_task", queue="newspaper_render")
def prepare_newspaper_page_task(
    *, session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    renderer: Optional[NewspaperPageRenderer] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Prepare one page on CPU without initializing an OCR engine."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED or not cfg.NEWSPAPER_RENDER_PREFETCH_PAGES:
        return {"status": "disabled"}
    if cfg.NEWSPAPER_WORKER_ROLE != "render":
        raise RuntimeError("CPU preparation requires the render worker role")
    if cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        snapshot = probe_hardware()
        reason = pressure_reason(snapshot, stage="render")
        if reason:
            return {"status": "resource_wait", "reason": reason}
        if snapshot.ram_available_mib < 4096 or (snapshot.cpu_load_per_core or 0) > 0.9:
            cfg = cfg.model_copy(update={"NEWSPAPER_RENDER_PREFETCH_PAGES": 1})
    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    page_renderer = renderer or _resolve_page_renderer(cfg)
    if page_renderer is None:
        raise RuntimeError("CPU preparation requires the configured PDF renderer")
    processor = NewspaperPageProcessor()
    worker_id = f"{RENDER_WORKER_PREFIX}{socket.gethostname()}:{os.getpid()}"
    with session_factory() as session:
        request, token, job_id = processor.claim_render_prefetch(session, worker_id=worker_id, settings=cfg)
    if request is None or token is None or job_id is None:
        return {"status": "idle"}

    def persist_asset(asset: RenderedPageAsset) -> bool:
        with session_factory() as session:
            return processor.persist_rendered_image(session, page_id=request.page_id, claim_token=token, asset=asset)

    started = time.perf_counter()
    try:
        prepared, asset = page_renderer.ensure_page_rendered(store, request, on_rendered_asset=persist_asset)
        processor.verify_available_assets(store, prepared)
        with session_factory() as session:
            if not processor.renew_lease(session, page_id=request.page_id, claim_token=token,
                                         lease_seconds=cfg.NEWSPAPER_OCR_LEASE_SECONDS):
                return {"status": "stale_claim", "page_id": str(request.page_id)}
        generate_and_store_page_preview(store, original_image_key=asset.asset_key,
                                        original_sha256=asset.sha256, overwrite=False, best_effort=True)
        with session_factory() as session:
            accepted = processor.finish_render_prefetch(session, page_id=request.page_id, claim_token=token)
        logger.info("Newspaper CPU preparation: page=%s accepted=%s ms=%.2f", request.page_id,
                    accepted, (time.perf_counter() - started) * 1000)
        return {"status": "prepared" if accepted else "stale_claim", "page_id": str(request.page_id)}
    except (StaleClaimError, StaleRenderClaimError):
        return {"status": "stale_claim", "page_id": str(request.page_id)}
    except Exception as exc:
        with session_factory() as session:
            outcome = processor.persist_failure(session, page_id=request.page_id, edition_id=request.edition_id,
                claim_token=token, attempt_number=request.attempt_number, error=exc, job_id=job_id, settings=cfg)
        return {"status": outcome.outcome, "page_id": str(request.page_id)}


@celery_app.task(name="eureka.newspaper.tasks.reconstruct_newspaper_page_task", queue="newspaper_reconstruct")
def reconstruct_newspaper_page_task(
    *, session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Reconstruct and persist previously inferred text entirely on CPU."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled"}
    if cfg.NEWSPAPER_WORKER_ROLE != "reconstruct":
        raise RuntimeError("CPU reconstruction requires the dedicated worker role")
    if cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        reason = pressure_reason(probe_hardware(), stage="reconstruct")
        if reason:
            return {"status": "resource_wait", "reason": reason}
    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    processor = NewspaperPageProcessor()
    worker_id = f"{RECONSTRUCTION_WORKER_PREFIX}{socket.gethostname()}:{os.getpid()}"
    with session_factory() as session:
        request, token, job_id, payload = processor.claim_reconstruction(session, worker_id=worker_id, settings=cfg)
    if request is None or token is None or job_id is None or payload is None:
        return {"status": "idle"}
    started = time.perf_counter()
    try:
        if (not request.rendered_image_key or not request.rendered_image_sha256
                or payload.get("page_id") != str(request.page_id)
                or payload.get("rendered_image_sha256") != request.rendered_image_sha256):
            raise NonRetryableOCRError("Reconstruction input no longer matches the verified page image.",
                                       error_code="PADDLE_RECONSTRUCTION_INPUT_MISMATCH")
        processor.verify_available_assets(store, request)
        inference = PaddleInferenceResult(**payload["inference"])
        engine = PaddleOCRGPUEngine(config=PaddleOCRGPUConfig(**inference.config), storage=store)
        result = engine.reconstruct_page(request, inference)
        if not result.extracted_text.strip():
            raise NonRetryableOCRError("No usable text was extracted.", error_code="EMPTY_OCR_TEXT")
        with session_factory() as session:
            outcome = processor.persist_success(session, page_id=request.page_id, edition_id=request.edition_id,
                                                claim_token=token, job_id=job_id, result=result)
    except Exception as exc:
        with session_factory() as session:
            outcome = processor.persist_failure(session, page_id=request.page_id, edition_id=request.edition_id,
                claim_token=token, attempt_number=request.attempt_number, error=exc, job_id=job_id, settings=cfg)
    logger.info("Newspaper CPU reconstruction: page=%s status=%s ms=%.2f", request.page_id,
                outcome.outcome, (time.perf_counter() - started) * 1000)
    return {"status": outcome.outcome, "page_id": str(request.page_id), "edition_status": outcome.edition_status}


@celery_app.task(
    name="eureka.newspaper.tasks.process_newspaper_page_task",
    queue="newspaper_ocr",
    bind=True,
)
def process_newspaper_page_task(
    self,
    page_id: str,
    job_id: Optional[str] = None,
    *,
    worker_id: Optional[str] = None,
    session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    engine: Optional[BaseOCREngine] = None,
    pdf_extractor: Optional[NativePDFTextExtractor] = None,
    renderer: Optional[NewspaperPageRenderer] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Process one newspaper page safely across short DB transactions (claim, render CAS, extraction CAS)."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "page_id": page_id}

    resolved_worker = worker_id or f"{socket.gethostname()}:{os.getpid()}:{getattr(self.request, 'id', 'direct')}"
    parsed_page_id = uuid.UUID(str(page_id))
    parsed_job_id = uuid.UUID(str(job_id)) if job_id else None
    processor = NewspaperPageProcessor()
    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    ocr_engine = engine or _resolve_ocr_engine(cfg, storage=store)
    resolved_pdf_extractor = pdf_extractor if pdf_extractor is not None else _resolve_pdf_extractor(cfg)
    resolved_renderer = renderer if renderer is not None else _resolve_page_renderer(cfg)

    # Transaction 1: Atomic lease claim (releases row lock before rendering/PDF/OCR execution)
    with session_factory() as claim_session:
        request, claim_token, early_outcome = processor.claim_page(
            claim_session,
            page_id=parsed_page_id,
            worker_id=resolved_worker,
            job_id=parsed_job_id,
            settings=cfg,
            require_active_job=bool(parsed_job_id and cfg.NEWSPAPER_RECONSTRUCTION_BACKLOG),
        )
    if early_outcome is not None or request is None or claim_token is None:
        # A dispatcher can publish while its short transaction still holds the page
        # lock. A broker delivery must retry that transient collision instead of
        # acknowledging the message and waiting for stale-dispatch recovery.
        if (early_outcome is not None and early_outcome.reason == "concurrent_claim_in_progress"
                and not self.request.called_directly):
            raise self.retry(countdown=min(2 ** self.request.retries, 15), max_retries=5)
        return {
            "status": early_outcome.outcome if early_outcome else "skipped",
            "reason": early_outcome.reason if early_outcome else None,
            "page_id": str(parsed_page_id),
        }

    def _persist_rendered_cb(asset: RenderedPageAsset) -> bool:
        with session_factory() as render_session:
            return processor.persist_rendered_image(
                render_session,
                page_id=request.page_id,
                claim_token=claim_token,
                asset=asset,
            )

    lease_renewer: BoundedLeaseRenewer = processor.make_lease_renewer(
        session_factory,
        page_id=request.page_id,
        claim_token=claim_token,
        lease_seconds=cfg.NEWSPAPER_OCR_LEASE_SECONDS,
        min_interval_seconds=min(30.0, max(1.0, cfg.NEWSPAPER_OCR_LEASE_SECONDS / 6.0)),
    )

    def check_gpu_pressure(in_progress: bool) -> None:
        if not cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED or not isinstance(ocr_engine, PaddleOCRGPUEngine):
            return
        snapshot = probe_hardware(include_gpu=True, device=cfg.NEWSPAPER_PADDLE_DEVICE)
        reason = pressure_reason(snapshot, stage="gpu", max_gpu_temperature=cfg.NEWSPAPER_ADAPTIVE_GPU_MAX_TEMP_C,
                                 model_warm=ocr_engine.is_initialized, in_progress=in_progress)
        if reason:
            raise AdaptiveResourcePause(reason)

    # Isolated execution outside DB locks: render/reuse PNG (persisted independently via CAS), then extract/OCR
    try:
        if cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
            cpu_reason = pressure_reason(probe_hardware(), stage="dispatch")
            if cpu_reason:
                raise AdaptiveResourcePause(cpu_reason)
        # The native-text gate can complete without GPU admission. Actual inference
        # is checked immediately before initializing the model and at tile boundaries.
        ocr_result = processor.execute_page_extraction(
            store,
            request,
            ocr_engine,
            pdf_extractor=resolved_pdf_extractor,
            renderer=resolved_renderer,
            on_rendered_asset=_persist_rendered_cb,
            lease_renewer=lease_renewer,
            settings=cfg,
            defer_paddle_reconstruction=bool(cfg.NEWSPAPER_RECONSTRUCTION_BACKLOG),
            resource_progress_check=check_gpu_pressure if cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED else None,
        )
        if isinstance(ocr_result, PaddleInferenceResult):
            payload = vars(ocr_result).copy()
            payload_size = 0
            try:
                encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                for chunk in encoder.iterencode(payload):
                    payload_size += len(chunk.encode("utf-8"))
                    if payload_size > _MAX_RECONSTRUCTION_PAYLOAD_BYTES:
                        break
            except (TypeError, ValueError):
                payload_size = _MAX_RECONSTRUCTION_PAYLOAD_BYTES + 1
            if payload_size <= _MAX_RECONSTRUCTION_PAYLOAD_BYTES:
                with session_factory() as session:
                    accepted = processor.handoff_reconstruction(session, page_id=request.page_id,
                        edition_id=request.edition_id, claim_token=claim_token, job_id=parsed_job_id,
                        inference_payload=payload)
                return {"status": "reconstruction_pending" if accepted else "stale_claim",
                        "page_id": str(request.page_id)}
            # Oversized or non-JSON input retains the original inline processing path.
            ocr_result = ocr_engine.reconstruct_page(request, ocr_result)
            if cfg.NEWSPAPER_REQUIRE_RENDERED_IMAGE and not ocr_result.extracted_text.strip():
                raise NonRetryableOCRError("No usable text was extracted.", error_code="EMPTY_OCR_TEXT")
        exec_error: Optional[Exception] = None
    except AdaptiveResourcePause as exc:
        with session_factory() as session:
            accepted = processor.pause_for_resources(session, page_id=request.page_id, edition_id=request.edition_id,
                job_id=parsed_job_id, claim_token=claim_token, reason=str(exc),
                delay_seconds=cfg.NEWSPAPER_ADAPTIVE_RECHECK_SECONDS)
        logger.info("Newspaper resource wait: page=%s reason=%s", request.page_id, exc)
        return {"status": "resource_wait" if accepted else "stale_claim", "reason": str(exc), "page_id": str(request.page_id)}
    except (StaleClaimError, StaleRenderClaimError) as exc:
        return {
            "status": "stale_claim",
            "reason": str(exc),
            "page_id": str(request.page_id),
            "attempt_count": request.attempt_number,
            "edition_status": None,
        }
    except Exception as exc:
        ocr_result = None
        exec_error = exc

    # Transaction 2: Strict claim_token Compare-And-Swap persistence
    with session_factory() as save_session:
        if exec_error is None and ocr_result is not None:
            outcome = processor.persist_success(
                save_session,
                page_id=request.page_id,
                edition_id=request.edition_id,
                claim_token=claim_token,
                result=ocr_result,
                job_id=parsed_job_id,
            )
        else:
            outcome = processor.persist_failure(
                save_session,
                page_id=request.page_id,
                edition_id=request.edition_id,
                claim_token=claim_token,
                attempt_number=request.attempt_number,
                error=exec_error or RuntimeError("Unknown page processing error"),
                job_id=parsed_job_id,
                settings=cfg,
            )

    return {
        "status": outcome.outcome,
        "reason": outcome.reason,
        "page_id": str(outcome.page_id),
        "attempt_count": outcome.attempt_count,
        "edition_status": outcome.edition_status,
    }


@celery_app.task(name="eureka.newspaper.tasks.recover_newspaper_leases_task", queue=NEWSPAPER_CONTROL_QUEUE)
def recover_newspaper_leases_task(
    *,
    session_factory: SessionContextFactory = sync_db_context,
    settings: Optional[Settings] = None,
) -> Dict[str, int | str]:
    """Sweep expired worker leases and stale unstarted dispatches."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled"}

    with session_factory() as session:
        summary = recover_expired_leases_and_dispatches(session, settings=cfg)
    return {
        "status": "ok",
        "expired_leases_requeued": summary.expired_leases_requeued,
        "expired_leases_failed": summary.expired_leases_failed,
        "stale_dispatches_requeued": summary.stale_dispatches_requeued,
        "stale_dispatches_reconciled": summary.stale_dispatches_reconciled,
        "stale_dispatches_failed": summary.stale_dispatches_failed,
    }


@celery_app.task(name="eureka.newspaper.tasks.poll_newspaper_sftp_task", queue=NEWSPAPER_CONTROL_QUEUE)
def poll_newspaper_sftp_task(
    *,
    session_factory: SessionContextFactory = sync_db_context,
    storage: Optional[LocalNewspaperStorage] = None,
    sftp_config: Optional[SFTPConnectionConfig] = None,
    transport: Optional[SFTPTransportProtocol] = None,
    acquisition_service: Optional[NewspaperAcquisitionService] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, object]:
    """Bounded scheduler-compatible outbound SFTP polling entrypoint (disabled by default)."""
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return {"status": "disabled", "reason": "NEWSPAPER_PIPELINE_ENABLED=false", "acquired": 0}
    if not cfg.NEWSPAPER_SFTP_ENABLED:
        return {"status": "disabled", "reason": "NEWSPAPER_SFTP_ENABLED=false", "acquired": 0}

    store = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    with session_factory() as session:
        summary = poll_sftp_feed(
            session,
            store,
            config=sftp_config,
            acquisition_service=acquisition_service,
            transport=transport,
            settings=cfg,
        )
    return {
        "status": summary.status,
        "acquired": summary.acquired_count,
        "deduplicated": summary.deduplicated_count,
        "skipped_incomplete": summary.skipped_incomplete_count,
        "failed": summary.failed_count,
        "inspected": summary.inspected_count,
        "total_candidates": summary.total_candidates,
        "disabled_reason": summary.disabled_reason,
    }
