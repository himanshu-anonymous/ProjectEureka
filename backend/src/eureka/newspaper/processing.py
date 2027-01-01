"""Asynchronous Newspaper outbox dispatch, lease claim, recovery, and rerun coordination (Phase 4A).

Preserves strict isolation from QUAD ingestion, IRF binding, and Neo4j `outbox_events`.
"""

from __future__ import annotations

import inspect
import logging
import threading
import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Sequence, Set, Tuple, Union

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from eureka.newspaper.pdf_text import NativePDFTextExtractor
    from eureka.newspaper.rendering import NewspaperPageRenderer, RenderedPageAsset
    from eureka.newspaper.ocr.paddle_gpu import PaddleInferenceResult

from eureka.core.config import Settings, get_settings
from eureka.newspaper.enums import (
    NewspaperEditionStatus,
    NewspaperOutboxStatus,
    NewspaperPageStatus,
)
from eureka.newspaper.models import (
    NewspaperEdition,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
)
from eureka.newspaper.ocr.base import (
    BaseOCREngine,
    NonRetryableOCRError,
    OCRFailureKind,
    OCRPageResult,
    OCRProcessingError,
    PageProcessingRequest,
    RetryableOCRError,
    RemoteOCRPending,
    normalize_ocr_result,
)
from eureka.newspaper.rendering import StaleRenderClaimError, generate_and_store_page_preview
from eureka.newspaper.repositories import enqueue_outbox_job, require_newspaper_pipeline_enabled
from eureka.newspaper.storage import (
    AssetNotFoundError,
    LocalNewspaperStorage,
    StorageIntegrityError,
)

logger = logging.getLogger("eureka.newspaper.processing")

PublishTaskFn = Callable[[NewspaperJobOutbox, str], str]
RENDER_WORKER_PREFIX = "newspaper-render:"
RECONSTRUCTION_WORKER_PREFIX = "newspaper-reconstruct:"
RECONSTRUCTION_JOB = "PAGE_RECONSTRUCT"


def _waiting_page_statuses() -> Tuple[str, ...]:
    return (NewspaperPageStatus.PENDING.value, NewspaperPageStatus.QUEUED.value,
            NewspaperPageStatus.RETRY_ELIGIBLE.value)



class StaleClaimError(StaleRenderClaimError):
    """Raised when an active worker loses its claim token or lease during processing or renewal."""

    def __init__(
        self,
        message: str = "Page claim token is no longer active; processing aborted.",
        *,
        error_code: str = "STALE_PAGE_CLAIM",
    ) -> None:
        super().__init__(message, error_code=error_code)


@dataclass(frozen=True)
class DispatchSummary:
    """Result counts returned by one outbox dispatcher poll cycle."""

    claimed_jobs: int
    dispatched_jobs: int
    reconciled_jobs: int
    deferred_jobs: int
    requeued_with_backoff: int
    failed_jobs: int
    task_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class PageProcessOutcome:
    """Deterministic result returned after attempting to process one newspaper page."""

    page_id: uuid.UUID
    outcome: str  # "completed" | "retry_scheduled" | "failed" | "skipped" | "stale_claim" | "not_found"
    reason: Optional[str] = None
    attempt_count: int = 0
    claim_token: Optional[uuid.UUID] = None
    edition_status: Optional[str] = None
    next_outbox_job_id: Optional[uuid.UUID] = None


@dataclass(frozen=True)
class RecoverySummary:
    """Result counts returned by one expired-lease and stale-dispatch sweep."""

    expired_leases_requeued: int
    expired_leases_failed: int
    stale_dispatches_requeued: int
    stale_dispatches_reconciled: int
    stale_dispatches_failed: int


_TERMINAL_EDITION_STATUSES = frozenset(
    {
        NewspaperEditionStatus.COMPLETED.value,
        NewspaperEditionStatus.PARTIAL_FAILURE.value,
        NewspaperEditionStatus.FAILED.value,
    }
)


def _utc_now(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _expire_identity(session: Session, model_cls: type[Any], entity_id: uuid.UUID) -> None:
    """Expire an in-session ORM instance if loaded so subsequent reads reflect SQL updates."""
    loaded = session.identity_map.get(session.identity_key(model_cls, (entity_id,)))
    if loaded is not None:
        session.expire(loaded)


def _compute_edition_status_from_pages(statuses: Sequence[str]) -> str:
    total = len(statuses)
    completed = sum(1 for s in statuses if s == NewspaperPageStatus.COMPLETED.value)
    failed = sum(1 for s in statuses if s == NewspaperPageStatus.FAILED.value)
    active = sum(
        1
        for s in statuses
        if s in (
            NewspaperPageStatus.PROCESSING.value,
            NewspaperPageStatus.RETRY_ELIGIBLE.value,
            NewspaperPageStatus.REMOTE_PENDING.value,
        )
    )

    if completed == total:
        return NewspaperEditionStatus.COMPLETED.value
    if failed == total:
        return NewspaperEditionStatus.FAILED.value
    if completed + failed == total:
        return NewspaperEditionStatus.PARTIAL_FAILURE.value
    if active > 0 or completed > 0 or failed > 0:
        return NewspaperEditionStatus.PROCESSING.value
    if any(s == NewspaperPageStatus.QUEUED.value for s in statuses):
        return NewspaperEditionStatus.QUEUED.value
    return NewspaperEditionStatus.REGISTERED.value


def _promote_edition_to_queued_if_registered(session: Session, edition_id: uuid.UUID) -> None:
    """Monotonically advance REGISTERED -> QUEUED without blocking or regressing active/terminal editions."""
    target_id = session.execute(
        select(NewspaperEdition.id)
        .where(
            NewspaperEdition.id == edition_id,
            NewspaperEdition.status == NewspaperEditionStatus.REGISTERED.value,
        )
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if target_id is None:
        return
    session.execute(
        update(NewspaperEdition)
        .where(
            NewspaperEdition.id == target_id,
            NewspaperEdition.status == NewspaperEditionStatus.REGISTERED.value,
        )
        .values(status=NewspaperEditionStatus.QUEUED.value)
        .execution_options(synchronize_session=False)
    )
    _expire_identity(session, NewspaperEdition, edition_id)


def refresh_edition_status(
    session: Session,
    edition_id: uuid.UUID,
    *,
    lock_edition: bool = True,
) -> Optional[str]:
    """Recompute and persist NewspaperEdition.status from its current page states.

    By default acquires a row lock (`FOR UPDATE`) on the parent `newspaper_editions`
    row so concurrent page completions serialize their status recomputation and
    observe each other's committed page states under PostgreSQL READ COMMITTED.
    When `lock_edition=False`, performs a non-blocking monotonic optimistic update
    that never regresses `PROCESSING` or terminal edition states.
    """
    # Flush pending session page writes first (even under autoflush=False) so page
    # locks always precede the parent edition lock and status reads observe our writes.
    session.flush()

    if lock_edition:
        edition = session.execute(
            select(NewspaperEdition)
            .where(NewspaperEdition.id == edition_id)
            .with_for_update()
        ).scalar_one_or_none()
        if edition is None:
            return None

        statuses = list(
            session.execute(
                select(NewspaperPage.status).where(NewspaperPage.edition_id == edition_id)
            ).scalars().all()
        )
        if not statuses:
            return edition.status

        new_status = _compute_edition_status_from_pages(statuses)
        edition.status = new_status
        session.flush()
        return new_status

    current_status = session.execute(
        select(NewspaperEdition.status).where(NewspaperEdition.id == edition_id)
    ).scalar_one_or_none()
    if current_status is None:
        return None

    statuses = list(
        session.execute(
            select(NewspaperPage.status).where(NewspaperPage.edition_id == edition_id)
        ).scalars().all()
    )
    if not statuses:
        return current_status

    new_status = _compute_edition_status_from_pages(statuses)
    if new_status == current_status:
        return current_status
    if current_status in _TERMINAL_EDITION_STATUSES:
        return current_status
    if current_status == NewspaperEditionStatus.PROCESSING.value and new_status in (
        NewspaperEditionStatus.REGISTERED.value,
        NewspaperEditionStatus.QUEUED.value,
    ):
        return current_status

    target_id = session.execute(
        select(NewspaperEdition.id)
        .where(
            NewspaperEdition.id == edition_id,
            NewspaperEdition.status == current_status,
        )
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if target_id is None:
        latest = session.execute(
            select(NewspaperEdition.status).where(NewspaperEdition.id == edition_id)
        ).scalar_one_or_none()
        return latest or current_status

    res = session.execute(
        update(NewspaperEdition)
        .where(
            NewspaperEdition.id == target_id,
            NewspaperEdition.status == current_status,
        )
        .values(status=new_status)
        .execution_options(synchronize_session=False)
    )
    if (res.rowcount or 0) > 0:
        _expire_identity(session, NewspaperEdition, edition_id)
        return new_status
    latest = session.execute(
        select(NewspaperEdition.status).where(NewspaperEdition.id == edition_id)
    ).scalar_one_or_none()
    return latest or current_status


def compute_retry_delay_seconds(
    attempt_number: int,
    *,
    base_seconds: int,
    override_seconds: Optional[int] = None,
) -> int:
    """Compute bounded exponential backoff in seconds."""
    if override_seconds is not None:
        return max(0, int(override_seconds))
    if base_seconds <= 0:
        return 0
    exponent = max(0, attempt_number - 1)
    return min(int(base_seconds) * (2 ** exponent), 900)


class NewspaperOutboxDispatcher:
    """Claims pending `newspaper_job_outbox` rows using PostgreSQL SKIP LOCKED and publishes tasks."""

    def dispatch_pending_jobs(
        self,
        session: Session,
        *,
        publisher: PublishTaskFn,
        settings: Optional[Settings] = None,
        batch_size: Optional[int] = None,
        edition_id: Optional[uuid.UUID] = None,
        now: Optional[datetime] = None,
    ) -> DispatchSummary:
        cfg = require_newspaper_pipeline_enabled(settings)
        curr_now = _utc_now(now)
        limit = batch_size or cfg.NEWSPAPER_OUTBOX_BATCH_SIZE
        if cfg.NEWSPAPER_OUTBOX_MAX_IN_FLIGHT:
            # Serialize capacity checks across dispatchers for the shared OCR queue.
            # The database retains the backlog, so waiting pages have no dispatch deadline.
            if session.get_bind().dialect.name == "postgresql":
                session.execute(text("SELECT pg_advisory_xact_lock(623419, 1)"))
            dispatched_pages = select(NewspaperJobOutbox.page_id).where(
                NewspaperJobOutbox.status == NewspaperOutboxStatus.DISPATCHED.value,
            )
            in_flight = session.scalar(select(func.count()).select_from(NewspaperPage).where(or_(
                and_(NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                     or_(NewspaperPage.worker_id.is_(None), and_(
                         ~NewspaperPage.worker_id.startswith(RENDER_WORKER_PREFIX),
                         ~NewspaperPage.worker_id.startswith(RECONSTRUCTION_WORKER_PREFIX)))),
                NewspaperPage.id.in_(dispatched_pages),
            ))) or 0
            limit = min(limit, cfg.NEWSPAPER_OUTBOX_MAX_IN_FLIGHT - in_flight)
            if limit <= 0:
                return DispatchSummary(0, 0, 0, 0, 0, 0)

        if cfg.NEWSPAPER_RECONSTRUCTION_BACKLOG:
            backlog = session.scalar(select(func.count()).select_from(NewspaperJobOutbox).where(
                NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB,
                NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            )) or 0
            if backlog >= cfg.NEWSPAPER_RECONSTRUCTION_BACKLOG:
                return DispatchSummary(0, 0, 0, 0, 0, 0)

        stmt = select(NewspaperJobOutbox).where(
            NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            NewspaperJobOutbox.job_type != RECONSTRUCTION_JOB,
            NewspaperJobOutbox.available_at <= curr_now,
            ~NewspaperJobOutbox.page_id.in_(select(NewspaperJobOutbox.page_id).where(
                NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB,
                NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            ).correlate(None)),
        )
        if cfg.NEWSPAPER_RENDER_PREFETCH_PAGES:
            # Only prepared, unclaimed pages can enter GPU dispatch. Render failures
            # and expired claims continue through the existing retry/recovery path.
            stmt = stmt.where(NewspaperJobOutbox.page_id.in_(
                select(NewspaperPage.id).where(or_(
                    and_(NewspaperPage.rendered_image_key.is_not(None),
                         NewspaperPage.rendered_image_sha256.is_not(None),
                         NewspaperPage.status.in_(_waiting_page_statuses())),
                    NewspaperPage.status.in_((NewspaperPageStatus.COMPLETED.value, NewspaperPageStatus.FAILED.value)),
                ))
            ))
        if edition_id is not None:
            stmt = stmt.where(NewspaperJobOutbox.edition_id == edition_id)
        stmt = (
            stmt.order_by(NewspaperJobOutbox.available_at.asc(), NewspaperJobOutbox.created_at.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        jobs = list(session.execute(stmt).scalars().all())
        if not jobs:
            return DispatchSummary(0, 0, 0, 0, 0, 0)

        dispatched = 0
        reconciled = 0
        deferred = 0
        requeued = 0
        failed = 0
        task_ids: List[str] = []
        touched_editions: Set[uuid.UUID] = set()

        for job in jobs:
            page = session.get(NewspaperPage, job.page_id)
            if page is None:
                job.status = NewspaperOutboxStatus.FAILED.value
                job.processed_at = curr_now
                job.last_error = f"Target newspaper_page {job.page_id} no longer exists."
                failed += 1
                continue

            if page.status == NewspaperPageStatus.COMPLETED.value:
                job.status = NewspaperOutboxStatus.PROCESSED.value
                job.processed_at = curr_now
                job.last_error = None
                reconciled += 1
                continue

            if page.status == NewspaperPageStatus.FAILED.value:
                job.status = NewspaperOutboxStatus.FAILED.value
                job.processed_at = curr_now
                job.last_error = page.last_error or "Target page already marked terminal FAILED."
                reconciled += 1
                continue

            if page.status == NewspaperPageStatus.PROCESSING.value:
                # Defer while another worker holds a lease; never flood duplicate work onto queue
                job.available_at = curr_now + timedelta(seconds=max(5, cfg.NEWSPAPER_OCR_RETRY_BASE_SECONDS))
                deferred += 1
                continue

            planned_task_id = str(uuid.uuid4())
            try:
                published_id = publisher(job, planned_task_id) or planned_task_id
            except Exception as exc:
                job.attempts += 1
                job.last_error = f"{type(exc).__name__}: {exc}"
                if job.attempts >= cfg.NEWSPAPER_OCR_MAX_ATTEMPTS:
                    job.status = NewspaperOutboxStatus.FAILED.value
                    job.processed_at = curr_now
                    failed += 1
                else:
                    delay = compute_retry_delay_seconds(
                        job.attempts,
                        base_seconds=cfg.NEWSPAPER_OCR_RETRY_BASE_SECONDS,
                    )
                    job.status = NewspaperOutboxStatus.PENDING.value
                    job.available_at = curr_now + timedelta(seconds=delay)
                    requeued += 1
                continue

            job.attempts += 1
            job.status = NewspaperOutboxStatus.DISPATCHED.value
            job.dispatched_at = curr_now
            job.celery_task_id = published_id
            job.last_error = None
            task_ids.append(published_id)

            if page.status in (
                NewspaperPageStatus.PENDING.value,
                NewspaperPageStatus.RETRY_ELIGIBLE.value,
            ):
                claimable_page_id = session.execute(
                    select(NewspaperPage.id)
                    .where(
                        NewspaperPage.id == job.page_id,
                        NewspaperPage.status.in_(
                            [
                                NewspaperPageStatus.PENDING.value,
                                NewspaperPageStatus.RETRY_ELIGIBLE.value,
                            ]
                        ),
                    )
                    .with_for_update(skip_locked=True)
                ).scalar_one_or_none()
                if claimable_page_id is not None:
                    session.execute(
                        update(NewspaperPage)
                        .where(
                            NewspaperPage.id == claimable_page_id,
                            NewspaperPage.status.in_(
                                [
                                    NewspaperPageStatus.PENDING.value,
                                    NewspaperPageStatus.RETRY_ELIGIBLE.value,
                                ]
                            ),
                        )
                        .values(status=NewspaperPageStatus.QUEUED.value)
                        .execution_options(synchronize_session=False)
                    )
                    _expire_identity(session, NewspaperPage, job.page_id)
            touched_editions.add(job.edition_id)
            dispatched += 1

        for ed_id in sorted(touched_editions):
            _promote_edition_to_queued_if_registered(session, ed_id)

        session.flush()
        return DispatchSummary(
            claimed_jobs=len(jobs),
            dispatched_jobs=dispatched,
            reconciled_jobs=reconciled,
            deferred_jobs=deferred,
            requeued_with_backoff=requeued,
            failed_jobs=failed,
            task_ids=tuple(task_ids),
        )


def _mark_job_status(
    session: Session,
    *,
    page_id: uuid.UUID,
    job_id: Optional[uuid.UUID],
    status: NewspaperOutboxStatus,
    when: datetime,
    last_error: Optional[str],
) -> None:
    if job_id is not None:
        job = session.get(NewspaperJobOutbox, job_id)
        if job is not None and job.status in (
            NewspaperOutboxStatus.PENDING.value,
            NewspaperOutboxStatus.DISPATCHED.value,
        ):
            job.status = status.value
            job.processed_at = when
            job.last_error = last_error
            if job.job_type == RECONSTRUCTION_JOB:
                job.payload = {"page_id": str(job.page_id)}
            return

    active_jobs = list(
        session.execute(
            select(NewspaperJobOutbox).where(
                NewspaperJobOutbox.page_id == page_id,
                NewspaperJobOutbox.status.in_(
                    [NewspaperOutboxStatus.PENDING.value, NewspaperOutboxStatus.DISPATCHED.value]
                ),
            )
        ).scalars().all()
    )
    for job in active_jobs:
        job.status = status.value
        job.processed_at = when
        job.last_error = last_error
        if job.job_type == RECONSTRUCTION_JOB:
            job.payload = {"page_id": str(job.page_id)}


class NewspaperPageProcessor:
    """Claims individual pages with lease tokens, runs BaseOCREngine, and persists results atomically."""

    def claim_page(
        self,
        session: Session,
        *,
        page_id: uuid.UUID,
        worker_id: str,
        job_id: Optional[uuid.UUID] = None,
        settings: Optional[Settings] = None,
        lease_seconds: Optional[int] = None,
        now: Optional[datetime] = None,
        require_active_job: bool = False,
    ) -> Tuple[Optional[PageProcessingRequest], Optional[uuid.UUID], Optional[PageProcessOutcome]]:
        """Atomically claim one page row using PostgreSQL SKIP LOCKED + lease TTL."""
        cfg = require_newspaper_pipeline_enabled(settings)
        curr_now = _utc_now(now)
        ttl = int(lease_seconds if lease_seconds is not None else cfg.NEWSPAPER_OCR_LEASE_SECONDS)

        stmt = (
            select(NewspaperPage)
            .where(NewspaperPage.id == page_id)
            .with_for_update(skip_locked=True)
        )
        page = session.execute(stmt).scalar_one_or_none()
        if page is None:
            exists = session.execute(select(NewspaperPage.id).where(NewspaperPage.id == page_id)).scalar_one_or_none()
            if exists is not None:
                return None, None, PageProcessOutcome(
                    page_id=page_id,
                    outcome="skipped",
                    reason="concurrent_claim_in_progress",
                )
            return None, None, PageProcessOutcome(
                page_id=page_id,
                outcome="not_found",
                reason="page_not_found",
            )

        if page.status == NewspaperPageStatus.COMPLETED.value:
            _mark_job_status(
                session,
                page_id=page.id,
                job_id=job_id,
                status=NewspaperOutboxStatus.PROCESSED,
                when=curr_now,
                last_error=None,
            )
            session.flush()
            return None, None, PageProcessOutcome(
                page_id=page.id,
                outcome="skipped",
                reason="already_completed",
                attempt_count=page.attempt_count,
                edition_status=refresh_edition_status(session, page.edition_id),
            )

        if page.status == NewspaperPageStatus.FAILED.value:
            _mark_job_status(
                session,
                page_id=page.id,
                job_id=job_id,
                status=NewspaperOutboxStatus.FAILED,
                when=curr_now,
                last_error=page.last_error,
            )
            session.flush()
            return None, None, PageProcessOutcome(
                page_id=page.id,
                outcome="skipped",
                reason="terminal_failed",
                attempt_count=page.attempt_count,
                edition_status=refresh_edition_status(session, page.edition_id),
            )

        if page.status == NewspaperPageStatus.PROCESSING.value:
            lease_exp = _ensure_utc(page.lease_expires_at)
            if lease_exp is None or lease_exp >= curr_now:
                return None, None, PageProcessOutcome(
                    page_id=page.id,
                    outcome="skipped",
                    reason="active_lease",
                    attempt_count=page.attempt_count,
                    claim_token=page.claim_token,
                )
            return None, None, PageProcessOutcome(
                page_id=page.id,
                outcome="skipped",
                reason="expired_lease_awaiting_recovery",
                attempt_count=page.attempt_count,
                claim_token=page.claim_token,
            )

        if (cfg.NEWSPAPER_RENDER_PREFETCH_PAGES and not worker_id.startswith((
                RENDER_WORKER_PREFIX, RECONSTRUCTION_WORKER_PREFIX))
                and (not page.rendered_image_key or not page.rendered_image_sha256)):
            return None, None, PageProcessOutcome(page_id=page_id, outcome="skipped", reason="awaiting_cpu_render")

        if require_active_job:
            job = session.get(NewspaperJobOutbox, job_id) if job_id else None
            if (job is None or job.page_id != page_id or job.status not in (
                    NewspaperOutboxStatus.PENDING.value, NewspaperOutboxStatus.DISPATCHED.value)
                    or job.job_type == RECONSTRUCTION_JOB):
                return None, None, PageProcessOutcome(page_id=page_id, outcome="skipped", reason="inactive_ocr_job")
        if not worker_id.startswith(RECONSTRUCTION_WORKER_PREFIX):
            pending_reconstruction = session.scalar(select(NewspaperJobOutbox.id).where(
                NewspaperJobOutbox.page_id == page_id, NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB,
                NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            ).limit(1))
            if pending_reconstruction is not None:
                return None, None, PageProcessOutcome(page_id=page_id, outcome="skipped", reason="reconstruction_pending")

        if page.status not in (
            NewspaperPageStatus.PENDING.value,
            NewspaperPageStatus.QUEUED.value,
            NewspaperPageStatus.RETRY_ELIGIBLE.value,
        ):
            return None, None, PageProcessOutcome(
                page_id=page.id,
                outcome="skipped",
                reason=f"unclaimable_status:{page.status}",
                attempt_count=page.attempt_count,
            )

        edition = session.get(NewspaperEdition, page.edition_id)
        if edition is None:
            return None, None, PageProcessOutcome(
                page_id=page.id,
                outcome="not_found",
                reason="edition_not_found",
            )
        publication = session.get(NewspaperPublication, edition.publication_id)

        claim_token = uuid.uuid4()
        page.status = NewspaperPageStatus.PROCESSING.value
        page.attempt_count += 1
        page.claimed_at = curr_now
        page.worker_id = worker_id
        page.claim_token = claim_token
        page.lease_expires_at = curr_now + timedelta(seconds=ttl)

        request = PageProcessingRequest(
            edition_id=edition.id,
            page_id=page.id,
            page_number=page.page_number,
            publication_code=publication.code if publication else "unknown",
            edition_code=edition.edition_code,
            publish_date=edition.publish_date,
            original_asset_key=edition.original_asset_key,
            original_sha256=edition.original_sha256,
            rendered_image_key=page.rendered_image_key,
            rendered_image_sha256=page.rendered_image_sha256,
            attempt_number=page.attempt_count,
            language=publication.language if publication else "mr",
            metadata=dict(edition.metadata_json or {}),
        )
        # Flush page claim first so lock order stays strictly newspaper_pages -> newspaper_editions.
        session.flush()
        ed_res = session.execute(
            update(NewspaperEdition)
            .where(
                NewspaperEdition.id == edition.id,
                NewspaperEdition.status.in_(
                    [
                        NewspaperEditionStatus.REGISTERED.value,
                        NewspaperEditionStatus.QUEUED.value,
                    ]
                ),
            )
            .values(status=NewspaperEditionStatus.PROCESSING.value)
            .execution_options(synchronize_session=False)
        )
        if (ed_res.rowcount or 0) > 0:
            _expire_identity(session, NewspaperEdition, edition.id)
        session.flush()
        return request, claim_token, None

    def claim_render_prefetch(
        self, session: Session, *, worker_id: str, settings: Settings,
        now: Optional[datetime] = None,
    ) -> Tuple[Optional[PageProcessingRequest], Optional[uuid.UUID], Optional[uuid.UUID]]:
        """Reserve a scheduled page for CPU preparation without publishing an OCR job."""
        cfg = require_newspaper_pipeline_enabled(settings)
        curr_now = _utc_now(now)
        if not cfg.NEWSPAPER_RENDER_PREFETCH_PAGES:
            return None, None, None
        if not worker_id.startswith(RENDER_WORKER_PREFIX):
            raise ValueError("Render claim requires the dedicated worker identity")
        if session.get_bind().dialect.name == "postgresql":
            # Serialize only the short selection and capacity transaction, not rendering.
            session.execute(text("SELECT pg_advisory_xact_lock(623419, 2)"))
        eligible_jobs = select(NewspaperJobOutbox.page_id).where(
            NewspaperJobOutbox.job_type != RECONSTRUCTION_JOB,
            NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            NewspaperJobOutbox.available_at <= curr_now,
        )
        rendering = and_(NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                         NewspaperPage.worker_id.startswith(RENDER_WORKER_PREFIX))
        prepared = and_(NewspaperPage.status.in_(_waiting_page_statuses()),
                        NewspaperPage.id.in_(eligible_jobs),
                        NewspaperPage.rendered_image_key.is_not(None),
                        NewspaperPage.rendered_image_sha256.is_not(None))
        buffer_count = session.scalar(select(func.count()).select_from(NewspaperPage).where(
            or_(rendering, prepared))) or 0
        if buffer_count >= cfg.NEWSPAPER_RENDER_PREFETCH_PAGES:
            return None, None, None
        candidate = session.execute(select(NewspaperPage.id, NewspaperJobOutbox.id).join(
            NewspaperJobOutbox, NewspaperJobOutbox.page_id == NewspaperPage.id,
        ).where(
            NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            NewspaperJobOutbox.job_type != RECONSTRUCTION_JOB,
            NewspaperJobOutbox.available_at <= curr_now,
            NewspaperPage.status.in_(_waiting_page_statuses()),
            or_(NewspaperPage.rendered_image_key.is_(None), NewspaperPage.rendered_image_sha256.is_(None)),
        ).order_by(NewspaperJobOutbox.available_at, NewspaperJobOutbox.created_at,
                   NewspaperPage.page_number).limit(1).with_for_update(of=NewspaperPage, skip_locked=True)).first()
        if candidate is None:
            return None, None, None
        page_id, job_id = candidate
        request, token, _ = self.claim_page(session, page_id=page_id, worker_id=worker_id,
                                           job_id=job_id, settings=cfg, now=curr_now)
        return request, token, job_id if request is not None else None

    def finish_render_prefetch(
        self, session: Session, *, page_id: uuid.UUID, claim_token: uuid.UUID,
        now: Optional[datetime] = None,
    ) -> bool:
        """Return a verified prepared page to its existing pending OCR job."""
        curr_now = _utc_now(now)
        result = session.execute(update(NewspaperPage).where(
            NewspaperPage.id == page_id,
            NewspaperPage.claim_token == claim_token,
            NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
            NewspaperPage.worker_id.startswith(RENDER_WORKER_PREFIX),
            NewspaperPage.lease_expires_at >= curr_now,
            NewspaperPage.rendered_image_key.is_not(None),
            NewspaperPage.rendered_image_sha256.is_not(None),
        ).values(status=NewspaperPageStatus.PENDING.value,
                 attempt_count=NewspaperPage.attempt_count - 1,
                 claim_token=None, claimed_at=None, worker_id=None, lease_expires_at=None,
                 last_error=None).execution_options(synchronize_session=False))
        _expire_identity(session, NewspaperPage, page_id)
        session.flush()
        return (result.rowcount or 0) == 1

    def handoff_reconstruction(
        self, session: Session, *, page_id: uuid.UUID, edition_id: uuid.UUID, job_id: Optional[uuid.UUID],
        claim_token: uuid.UUID, inference_payload: Dict[str, Any], now: Optional[datetime] = None,
    ) -> bool:
        """Atomically release the GPU lease and enqueue private CPU reconstruction data."""
        curr_now = _utc_now(now)
        result = session.execute(update(NewspaperPage).where(
            NewspaperPage.id == page_id, NewspaperPage.edition_id == edition_id,
            NewspaperPage.claim_token == claim_token,
            NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
            NewspaperPage.lease_expires_at >= curr_now,
            NewspaperPage.rendered_image_key.is_not(None), NewspaperPage.rendered_image_sha256.is_not(None),
        ).values(status=NewspaperPageStatus.PENDING.value, attempt_count=NewspaperPage.attempt_count - 1,
                 claim_token=None, claimed_at=None, worker_id=None, lease_expires_at=None,
                 last_error=None).execution_options(synchronize_session=False))
        if (result.rowcount or 0) != 1:
            return False
        _mark_job_status(session, page_id=page_id, job_id=job_id, status=NewspaperOutboxStatus.PROCESSED,
                         when=curr_now, last_error=None)
        image_sha256 = session.scalar(select(NewspaperPage.rendered_image_sha256).where(NewspaperPage.id == page_id))
        enqueue_outbox_job(session, edition_id=edition_id, page_id=page_id, job_type=RECONSTRUCTION_JOB,
                           payload={"page_id": str(page_id), "rendered_image_sha256": image_sha256,
                                    "inference": inference_payload}, available_at=curr_now)
        _expire_identity(session, NewspaperPage, page_id)
        session.flush()
        return True

    def claim_reconstruction(self, session: Session, *, worker_id: str, settings: Settings,
                             now: Optional[datetime] = None) -> Tuple[
                                 Optional[PageProcessingRequest], Optional[uuid.UUID],
                                 Optional[uuid.UUID], Optional[Dict[str, Any]]]:
        """Claim a durable CPU-stage job without routing it through the GPU broker queue."""
        curr_now = _utc_now(now)
        if not worker_id.startswith(RECONSTRUCTION_WORKER_PREFIX):
            raise ValueError("Reconstruction claim requires the dedicated worker identity")
        candidate = session.execute(select(NewspaperPage.id, NewspaperJobOutbox).join(
            NewspaperJobOutbox, NewspaperJobOutbox.page_id == NewspaperPage.id,
        ).where(NewspaperJobOutbox.job_type == RECONSTRUCTION_JOB,
                NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
                NewspaperJobOutbox.available_at <= curr_now,
                NewspaperPage.status.in_(_waiting_page_statuses()),
        ).order_by(NewspaperJobOutbox.available_at, NewspaperJobOutbox.created_at).limit(1)
          .with_for_update(of=NewspaperPage, skip_locked=True)).first()
        if candidate is None:
            return None, None, None, None
        page_id, job = candidate
        request, token, _ = self.claim_page(session, page_id=page_id, worker_id=worker_id,
                                           job_id=job.id, settings=settings, now=curr_now)
        if request is None:
            return None, None, None, None
        return request, token, job.id, dict(job.payload)

    def pause_for_resources(
        self, session: Session, *, page_id: uuid.UUID, edition_id: uuid.UUID, job_id: Optional[uuid.UUID],
        claim_token: uuid.UUID, reason: str, delay_seconds: int, now: Optional[datetime] = None,
    ) -> bool:
        """Release a pressure-stopped claim and re-arm work without spending an OCR attempt."""
        curr_now = _utc_now(now)
        result = session.execute(update(NewspaperPage).where(
            NewspaperPage.id == page_id, NewspaperPage.edition_id == edition_id,
            NewspaperPage.claim_token == claim_token,
            NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
            NewspaperPage.lease_expires_at >= curr_now,
            NewspaperPage.attempt_count > 0,
        ).values(status=NewspaperPageStatus.RETRY_ELIGIBLE.value,
                 attempt_count=NewspaperPage.attempt_count - 1,
                 claim_token=None, claimed_at=None, worker_id=None, lease_expires_at=None,
                 last_error=f"RESOURCE_WAIT: {reason}").execution_options(synchronize_session=False))
        if (result.rowcount or 0) != 1:
            return False
        _mark_job_status(session, page_id=page_id, job_id=job_id, status=NewspaperOutboxStatus.PROCESSED,
                         when=curr_now, last_error=f"RESOURCE_WAIT: {reason}")
        enqueue_outbox_job(session, edition_id=edition_id, page_id=page_id, job_type="PAGE_OCR_RESOURCE_WAIT",
                           payload={"page_id": str(page_id), "resource_reason": reason},
                           available_at=curr_now + timedelta(seconds=delay_seconds))
        _expire_identity(session, NewspaperPage, page_id)
        refresh_edition_status(session, edition_id)
        session.flush()
        return True

    def renew_lease(
        self,
        session: Session,
        *,
        page_id: uuid.UUID,
        claim_token: uuid.UUID,
        lease_seconds: int,
        now: Optional[datetime] = None,
    ) -> bool:
        """Extend an active worker lease atomically while preventing stale workers from renewing."""
        curr_now = _utc_now(now)
        res = session.execute(
            update(NewspaperPage)
            .where(
                NewspaperPage.id == page_id,
                NewspaperPage.claim_token == claim_token,
                NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                NewspaperPage.lease_expires_at >= curr_now,
            )
            .values(lease_expires_at=curr_now + timedelta(seconds=int(lease_seconds)))
            .execution_options(synchronize_session=False)
        )
        if (res.rowcount or 0) == 1:
            _expire_identity(session, NewspaperPage, page_id)
        session.flush()
        return (res.rowcount or 0) == 1

    def make_lease_renewer(
        self,
        session_or_factory: Union[Session, Callable[[], AbstractContextManager[Session]]],
        *,
        page_id: uuid.UUID,
        claim_token: uuid.UUID,
        lease_seconds: Optional[int] = None,
        max_extensions: int = 24,
        max_total_seconds: Optional[int] = None,
        min_interval_seconds: float = 0.0,
        settings: Optional[Settings] = None,
        clock: Optional[Callable[[], datetime]] = None,
        started_at: Optional[datetime] = None,
    ) -> "BoundedLeaseRenewer":
        """Build a bounded, claim_token-scoped lease renewal callback for long-running tasks."""
        resolved_lease = (
            int(lease_seconds)
            if lease_seconds is not None
            else int((settings or get_settings()).NEWSPAPER_OCR_LEASE_SECONDS)
        )
        return BoundedLeaseRenewer(
            self,
            session_or_factory,
            page_id=page_id,
            claim_token=claim_token,
            lease_seconds=resolved_lease,
            max_extensions=max_extensions,
            max_total_seconds=max_total_seconds,
            min_interval_seconds=min_interval_seconds,
            clock=clock,
            started_at=started_at,
        )

    def persist_rendered_image(
        self,
        session: Session,
        *,
        page_id: uuid.UUID,
        claim_token: uuid.UUID,
        asset: "RenderedPageAsset",
        now: Optional[datetime] = None,
    ) -> bool:
        """Persist rendered page image key/SHA-256 via strict claim_token + lease CAS."""
        curr_now = _utc_now(now)
        res = session.execute(
            update(NewspaperPage)
            .where(
                NewspaperPage.id == page_id,
                NewspaperPage.claim_token == claim_token,
                NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                NewspaperPage.lease_expires_at >= curr_now,
            )
            .values(
                rendered_image_key=asset.asset_key,
                rendered_image_sha256=asset.sha256,
            )
            .execution_options(synchronize_session=False)
        )
        if (res.rowcount or 0) == 1:
            _expire_identity(session, NewspaperPage, page_id)
        session.flush()
        return (res.rowcount or 0) == 1

    def verify_available_assets(
        self,
        storage: LocalNewspaperStorage,
        request: PageProcessingRequest,
    ) -> None:
        """Verify stored PDF/page assets via SHA-256 without fabricating missing rendered images."""
        try:
            if request.rendered_image_key:
                if not storage.exists(request.rendered_image_key):
                    raise NonRetryableOCRError(
                        f"Missing rendered page asset: {request.rendered_image_key}",
                        error_code="MISSING_RENDERED_IMAGE",
                    )
                if request.rendered_image_sha256 and not storage.verify_integrity(
                    request.rendered_image_key,
                    request.rendered_image_sha256,
                ):
                    raise NonRetryableOCRError(
                        f"SHA-256 mismatch on rendered page asset: {request.rendered_image_key}",
                        error_code="CORRUPT_RENDERED_IMAGE",
                    )
                return

            if not storage.exists(request.original_asset_key):
                raise NonRetryableOCRError(
                    f"Missing original edition asset: {request.original_asset_key}",
                    error_code="MISSING_ORIGINAL_ASSET",
                )
            if not storage.verify_integrity(request.original_asset_key, request.original_sha256):
                raise NonRetryableOCRError(
                    f"SHA-256 mismatch on original edition asset: {request.original_asset_key}",
                    error_code="CORRUPT_ORIGINAL_ASSET",
                )
        except (AssetNotFoundError, StorageIntegrityError) as exc:
            raise NonRetryableOCRError(str(exc), error_code="STORAGE_INTEGRITY_ERROR") from exc

    def persist_success(
        self,
        session: Session,
        *,
        page_id: uuid.UUID,
        edition_id: uuid.UUID,
        claim_token: uuid.UUID,
        result: OCRPageResult,
        job_id: Optional[uuid.UUID] = None,
        now: Optional[datetime] = None,
    ) -> PageProcessOutcome:
        """Commit OCR output using strict Compare-And-Swap on claim_token and unexpired lease."""
        curr_now = _utc_now(now)
        normalized = normalize_ocr_result(result)

        stmt = (
            update(NewspaperPage)
            .where(
                NewspaperPage.id == page_id,
                NewspaperPage.claim_token == claim_token,
                NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                NewspaperPage.lease_expires_at >= curr_now,
            )
            .values(
                ocr_text=normalized.extracted_text,
                extraction_method=normalized.extraction_method.value,
                ocr_engine=normalized.engine_name,
                ocr_model_version=normalized.engine_version,
                confidence=normalized.confidence,
                status=NewspaperPageStatus.COMPLETED.value,
                claim_token=None,
                lease_expires_at=None,
                last_error=None,
            )
            .execution_options(synchronize_session=False)
        )
        res = session.execute(stmt)
        if (res.rowcount or 0) == 0:
            session.flush()
            return PageProcessOutcome(
                page_id=page_id,
                outcome="stale_claim",
                reason="claim_token_mismatch_or_lease_expired",
                claim_token=claim_token,
            )
        _expire_identity(session, NewspaperPage, page_id)

        _mark_job_status(
            session,
            page_id=page_id,
            job_id=job_id,
            status=NewspaperOutboxStatus.PROCESSED,
            when=curr_now,
            last_error=None,
        )
        ed_status = refresh_edition_status(session, edition_id)
        session.flush()
        page_row = session.get(NewspaperPage, page_id)
        return PageProcessOutcome(
            page_id=page_id,
            outcome="completed",
            attempt_count=page_row.attempt_count if page_row else 0,
            claim_token=claim_token,
            edition_status=ed_status,
        )

    def persist_failure(
        self,
        session: Session,
        *,
        page_id: uuid.UUID,
        edition_id: uuid.UUID,
        claim_token: uuid.UUID,
        attempt_number: int,
        error: Exception,
        job_id: Optional[uuid.UUID] = None,
        settings: Optional[Settings] = None,
        now: Optional[datetime] = None,
    ) -> PageProcessOutcome:
        """Persist bounded retry or terminal failure using claim_token CAS."""
        cfg = require_newspaper_pipeline_enabled(settings)
        curr_now = _utc_now(now)

        if isinstance(error, OCRProcessingError):
            retryable = error.failure_kind == OCRFailureKind.RETRYABLE
            error_text = f"[{error.error_code}] {error}"
            retry_override = error.retry_after_seconds
        else:
            retryable = False
            error_text = f"[{type(error).__name__}] {error}"
            retry_override = None

        remote_pending = isinstance(error, RemoteOCRPending)
        can_retry = retryable and (attempt_number < cfg.NEWSPAPER_OCR_MAX_ATTEMPTS)
        if remote_pending:
            target_status = NewspaperPageStatus.REMOTE_PENDING.value
        else:
            target_status = NewspaperPageStatus.RETRY_ELIGIBLE.value if can_retry else NewspaperPageStatus.FAILED.value

        stmt = (
            update(NewspaperPage)
            .where(
                NewspaperPage.id == page_id,
                NewspaperPage.claim_token == claim_token,
                NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                NewspaperPage.lease_expires_at >= curr_now,
            )
            .values(
                status=target_status,
                claim_token=None,
                lease_expires_at=None,
                last_error=error_text,
            )
            .execution_options(synchronize_session=False)
        )
        res = session.execute(stmt)
        if (res.rowcount or 0) == 0:
            session.flush()
            return PageProcessOutcome(
                page_id=page_id,
                outcome="stale_claim",
                reason="claim_token_mismatch_or_lease_expired",
                claim_token=claim_token,
            )
        _expire_identity(session, NewspaperPage, page_id)

        next_job_id: Optional[uuid.UUID] = None
        if remote_pending:
            _mark_job_status(
                session, page_id=page_id, job_id=job_id,
                status=NewspaperOutboxStatus.PROCESSED, when=curr_now, last_error=None,
            )
            outcome_label = "remote_pending"
        elif can_retry:
            _mark_job_status(
                session,
                page_id=page_id,
                job_id=job_id,
                status=NewspaperOutboxStatus.PROCESSED,
                when=curr_now,
                last_error=error_text,
            )
            delay = compute_retry_delay_seconds(
                attempt_number,
                base_seconds=cfg.NEWSPAPER_OCR_RETRY_BASE_SECONDS,
                override_seconds=retry_override,
            )
            retry_job = enqueue_outbox_job(
                session,
                edition_id=edition_id,
                page_id=page_id,
                job_type="PAGE_OCR_RETRY",
                payload={
                    "edition_id": str(edition_id),
                    "page_id": str(page_id),
                    "retry_after_attempt": attempt_number,
                },
                available_at=curr_now + timedelta(seconds=delay),
            )
            next_job_id = retry_job.id
            outcome_label = "retry_scheduled"
        else:
            _mark_job_status(
                session,
                page_id=page_id,
                job_id=job_id,
                status=NewspaperOutboxStatus.FAILED,
                when=curr_now,
                last_error=error_text,
            )
            outcome_label = "failed"

        ed_status = refresh_edition_status(session, edition_id)
        session.flush()
        return PageProcessOutcome(
            page_id=page_id,
            outcome=outcome_label,
            reason=error_text,
            attempt_count=attempt_number,
            claim_token=claim_token,
            edition_status=ed_status,
            next_outbox_job_id=next_job_id,
        )

    def execute_page_extraction(
        self,
        storage: LocalNewspaperStorage,
        request: PageProcessingRequest,
        engine: BaseOCREngine,
        *,
        pdf_extractor: Optional["NativePDFTextExtractor"] = None,
        renderer: Optional["NewspaperPageRenderer"] = None,
        on_rendered_asset: Optional[Callable[["RenderedPageAsset"], bool]] = None,
        lease_renewer: Optional[Callable[[], bool]] = None,
        settings: Optional[Settings] = None,
        defer_paddle_reconstruction: bool = False,
        resource_progress_check: Optional[Callable[[bool], None]] = None,
    ) -> Union[OCRPageResult, "PaddleInferenceResult"]:
        """Render/reuse page image, check native PDF text conservatively, or invoke BaseOCREngine."""
        render_enabled = True if settings is None else bool(settings.NEWSPAPER_PDF_RENDER_ENABLED)
        active_request = request
        renewed_post_render = False
        if renderer is not None and render_enabled:
            active_request, rendered_asset = renderer.ensure_page_rendered(
                storage,
                active_request,
                on_rendered_asset=on_rendered_asset,
            )
            if lease_renewer is not None and not rendered_asset.reused_existing:
                _renew_lease_or_abort(lease_renewer, stage="post_render", page_id=active_request.page_id)
                renewed_post_render = True

        if settings is not None and settings.NEWSPAPER_REQUIRE_RENDERED_IMAGE:
            if not active_request.rendered_image_key or not active_request.rendered_image_sha256:
                raise NonRetryableOCRError(
                    "A verified rendered page image is required before text extraction.",
                    error_code="RENDER_REQUIRED",
                )
        self.verify_available_assets(storage, active_request)

        # Derive or reuse the lightweight display preview for every processed page
        # (independent of native PDF extraction or OCR outcome; failure is strictly isolated).
        if active_request.rendered_image_key and active_request.rendered_image_sha256:
            generate_and_store_page_preview(
                storage,
                original_image_key=active_request.rendered_image_key,
                original_sha256=active_request.rendered_image_sha256,
                overwrite=False,
                best_effort=True,
            )

        pdf_enabled = True if settings is None else bool(settings.NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED)
        is_pdf_candidate = (
            pdf_extractor is not None
            and pdf_enabled
            and active_request.original_asset_key.lower().endswith(".pdf")
        )
        if is_pdf_candidate:
            try:
                pdf_bytes = storage.read_bytes(
                    active_request.original_asset_key,
                    expected_sha256=active_request.original_sha256,
                )
            except (AssetNotFoundError, StorageIntegrityError) as exc:
                raise NonRetryableOCRError(str(exc), error_code="STORAGE_INTEGRITY_ERROR") from exc

            pdf_result, decision, _ = pdf_extractor.extract_and_evaluate(
                pdf_bytes,
                page_number=active_request.page_number,
                language=active_request.language,
            )
            logger.info(
                "PDF native text usability evaluation: edition=%s page=%s usable=%s reason=%s",
                active_request.edition_id,
                active_request.page_number,
                decision.usable,
                decision.reason_code.value,
            )
            if pdf_result is not None:
                return pdf_result

        if lease_renewer is not None and not renewed_post_render:
            _renew_lease_or_abort(lease_renewer, stage="pre_ocr", page_id=active_request.page_id)

        if resource_progress_check is not None:
            resource_progress_check(False)
        progress_hook: Optional[Callable[..., None]] = None
        if lease_renewer is not None or resource_progress_check is not None:
            def _progress_hook(_stage: str = "ocr_progress") -> None:
                if lease_renewer is not None:
                    _renew_lease_or_abort(lease_renewer, stage=_stage, page_id=active_request.page_id)
                if resource_progress_check is not None:
                    resource_progress_check(True)

            progress_hook = _progress_hook

        if defer_paddle_reconstruction:
            from eureka.newspaper.ocr.paddle_gpu import PaddleOCRGPUEngine
            if (isinstance(engine, PaddleOCRGPUEngine) and active_request.rendered_image_key
                    and active_request.rendered_image_sha256):
                return engine.infer_page(active_request, progress_callback=progress_hook)
        result = _invoke_engine_with_progress(engine, active_request, progress_callback=progress_hook)
        if settings is not None and settings.NEWSPAPER_REQUIRE_RENDERED_IMAGE and not result.extracted_text.strip():
            raise NonRetryableOCRError(
                "No usable text was extracted. The verified page image remains available.",
                error_code="EMPTY_OCR_TEXT",
            )
        return result

    def process_page(
        self,
        session: Session,
        storage: LocalNewspaperStorage,
        engine: BaseOCREngine,
        *,
        page_id: uuid.UUID,
        worker_id: str = "newspaper-worker",
        job_id: Optional[uuid.UUID] = None,
        settings: Optional[Settings] = None,
        lease_seconds: Optional[int] = None,
        claim_now: Optional[datetime] = None,
        persist_now: Optional[datetime] = None,
        pdf_extractor: Optional["NativePDFTextExtractor"] = None,
        renderer: Optional["NewspaperPageRenderer"] = None,
        lease_renewer: Optional[Callable[[], bool]] = None,
    ) -> PageProcessOutcome:
        """Full single-session convenience flow: claim -> render -> asset verify -> PDF/OCR -> CAS persist."""
        request, claim_token, early_outcome = self.claim_page(
            session,
            page_id=page_id,
            worker_id=worker_id,
            job_id=job_id,
            settings=settings,
            lease_seconds=lease_seconds,
            now=claim_now,
        )
        if early_outcome is not None or request is None or claim_token is None:
            return early_outcome  # type: ignore[return-value]

        try:
            result = self.execute_page_extraction(
                storage,
                request,
                engine,
                pdf_extractor=pdf_extractor,
                renderer=renderer,
                on_rendered_asset=lambda asset: self.persist_rendered_image(
                    session,
                    page_id=request.page_id,
                    claim_token=claim_token,
                    asset=asset,
                    now=persist_now or claim_now,
                ),
                lease_renewer=lease_renewer,
                settings=settings,
            )
        except (StaleClaimError, StaleRenderClaimError) as exc:
            return PageProcessOutcome(
                page_id=request.page_id,
                outcome="stale_claim",
                reason=str(exc),
                attempt_count=request.attempt_number,
                claim_token=claim_token,
            )
        except Exception as exc:
            return self.persist_failure(
                session,
                page_id=request.page_id,
                edition_id=request.edition_id,
                claim_token=claim_token,
                attempt_number=request.attempt_number,
                error=exc,
                job_id=job_id,
                settings=settings,
                now=persist_now or claim_now,
            )

        return self.persist_success(
            session,
            page_id=request.page_id,
            edition_id=request.edition_id,
            claim_token=claim_token,
            result=result,
            job_id=job_id,
            now=persist_now or claim_now,
        )


class BoundedLeaseRenewer:
    """Thread-safe, strictly bounded lease renewal callback scoped to one claim_token."""

    def __init__(
        self,
        processor: NewspaperPageProcessor,
        session_or_factory: Union[Session, Callable[[], AbstractContextManager[Session]]],
        *,
        page_id: uuid.UUID,
        claim_token: uuid.UUID,
        lease_seconds: int,
        max_extensions: int = 24,
        max_total_seconds: Optional[int] = None,
        min_interval_seconds: float = 0.0,
        clock: Optional[Callable[[], datetime]] = None,
        started_at: Optional[datetime] = None,
    ) -> None:
        if int(lease_seconds) < 1:
            raise ValueError(f"lease_seconds must be >= 1, got {lease_seconds}")
        if int(max_extensions) < 0:
            raise ValueError(f"max_extensions must be >= 0, got {max_extensions}")
        if float(min_interval_seconds) < 0.0:
            raise ValueError(f"min_interval_seconds must be >= 0.0, got {min_interval_seconds}")
        resolved_max_total = (
            int(max_total_seconds)
            if max_total_seconds is not None
            else max(int(lease_seconds) * 4, int(lease_seconds))
        )
        if resolved_max_total < 1:
            raise ValueError(f"max_total_seconds must be >= 1, got {resolved_max_total}")

        self._processor = processor
        self._session_or_factory = session_or_factory
        self.page_id = page_id
        self.claim_token = claim_token
        self.lease_seconds = int(lease_seconds)
        self.max_extensions = int(max_extensions)
        self.max_total_seconds = resolved_max_total
        self.min_interval_seconds = float(min_interval_seconds)
        self._clock = clock
        self.started_at = _utc_now(started_at if started_at is not None else (clock() if clock is not None else None))
        self.extensions_used = 0
        self.last_stop_reason: Optional[str] = None
        self._last_renewed_at: Optional[datetime] = None
        self._lock = threading.Lock()

    @property
    def remaining_extensions(self) -> int:
        return max(0, self.max_extensions - self.extensions_used)

    def __call__(self) -> bool:
        with self._lock:
            curr_now = _utc_now(self._clock() if self._clock is not None else None)
            deadline = self.started_at + timedelta(seconds=self.max_total_seconds)
            remaining_wall_seconds = (deadline - curr_now).total_seconds()
            if remaining_wall_seconds < 1.0:
                self.last_stop_reason = "max_wall_time_reached"
                return False

            if self.min_interval_seconds > 0.0 and self._last_renewed_at is not None:
                if (curr_now - self._last_renewed_at).total_seconds() < self.min_interval_seconds:
                    return True

            if self.extensions_used >= self.max_extensions:
                self.last_stop_reason = "max_extensions_reached"
                return False

            effective_lease = min(self.lease_seconds, int(remaining_wall_seconds))
            if isinstance(self._session_or_factory, Session):
                renewed = self._processor.renew_lease(
                    self._session_or_factory,
                    page_id=self.page_id,
                    claim_token=self.claim_token,
                    lease_seconds=effective_lease,
                    now=curr_now,
                )
            else:
                with self._session_or_factory() as renew_session:
                    renewed = self._processor.renew_lease(
                        renew_session,
                        page_id=self.page_id,
                        claim_token=self.claim_token,
                        lease_seconds=effective_lease,
                        now=curr_now,
                    )

            if not renewed:
                self.last_stop_reason = "claim_lost"
                return False

            self.extensions_used += 1
            self._last_renewed_at = curr_now
            self.last_stop_reason = None
            return True


def _renew_lease_or_abort(
    lease_renewer: Callable[[], bool],
    *,
    stage: str,
    page_id: uuid.UUID,
) -> None:
    accepted = bool(lease_renewer())
    if accepted:
        return
    stop_reason = getattr(lease_renewer, "last_stop_reason", None)
    if stop_reason in ("max_extensions_reached", "max_wall_time_reached"):
        raise RetryableOCRError(
            f"Bounded lease renewal cap reached ({stop_reason}) at stage '{stage}' "
            f"for page {page_id}; aborting attempt.",
            error_code="LEASE_RENEWAL_CAP_EXCEEDED",
        )
    raise StaleClaimError(
        f"Page claim token lost or lease expired during '{stage}' for page {page_id}; "
        "aborting stale worker.",
        error_code="STALE_PAGE_CLAIM",
    )


def _invoke_engine_with_progress(
    engine: BaseOCREngine,
    request: PageProcessingRequest,
    *,
    progress_callback: Optional[Callable[..., None]] = None,
) -> OCRPageResult:
    if progress_callback is not None:
        try:
            params = inspect.signature(engine.process_page).parameters
        except (TypeError, ValueError):
            params = {}
        if "progress_callback" in params:
            return engine.process_page(request, progress_callback=progress_callback)  # type: ignore[call-arg]
    return engine.process_page(request)


def recover_expired_leases_and_dispatches(
    session: Session,
    *,
    settings: Optional[Settings] = None,
    now: Optional[datetime] = None,
) -> RecoverySummary:
    """Safely reclaim expired PROCESSING leases and crashed/unstarted DISPATCHED outbox jobs."""
    cfg = require_newspaper_pipeline_enabled(settings)
    curr_now = _utc_now(now)
    touched_editions: Set[uuid.UUID] = set()

    expired_leases_requeued = 0
    expired_leases_failed = 0
    stale_dispatches_requeued = 0
    stale_dispatches_reconciled = 0
    stale_dispatches_failed = 0

    # 1. Expired PROCESSING page leases (never reclaims active unexpired pages)
    expired_pages = list(
        session.execute(
            select(NewspaperPage)
            .where(
                NewspaperPage.status == NewspaperPageStatus.PROCESSING.value,
                NewspaperPage.lease_expires_at.is_not(None),
                NewspaperPage.lease_expires_at < curr_now,
            )
            .with_for_update(skip_locked=True)
        ).scalars().all()
    )

    for page in expired_pages:
        touched_editions.add(page.edition_id)
        page.claim_token = None
        page.worker_id = None
        page.claimed_at = None
        page.lease_expires_at = None

        if page.attempt_count < cfg.NEWSPAPER_OCR_MAX_ATTEMPTS:
            err_msg = "LEASE_EXPIRED: Worker lease expired before completion; requeued by recovery."
            page.status = NewspaperPageStatus.RETRY_ELIGIBLE.value
            page.last_error = err_msg
            _mark_job_status(
                session,
                page_id=page.id,
                job_id=None,
                status=NewspaperOutboxStatus.PROCESSED,
                when=curr_now,
                last_error=err_msg,
            )
            enqueue_outbox_job(
                session,
                edition_id=page.edition_id,
                page_id=page.id,
                job_type="PAGE_OCR_LEASE_RECOVERY",
                payload={"edition_id": str(page.edition_id), "page_id": str(page.id)},
                available_at=curr_now,
            )
            expired_leases_requeued += 1
        else:
            err_msg = (
                f"MAX_ATTEMPTS_EXCEEDED: Worker lease expired on attempt "
                f"{page.attempt_count}/{cfg.NEWSPAPER_OCR_MAX_ATTEMPTS}."
            )
            page.status = NewspaperPageStatus.FAILED.value
            page.last_error = err_msg
            _mark_job_status(
                session,
                page_id=page.id,
                job_id=None,
                status=NewspaperOutboxStatus.FAILED,
                when=curr_now,
                last_error=err_msg,
            )
            expired_leases_failed += 1

    # Flush Block 1 page/outbox updates (essential under autoflush=False) before scanning stale dispatches.
    session.flush()

    # 2. Stale DISPATCHED outbox rows (crash between publish/commit or dropped broker message)
    stale_cutoff = curr_now - timedelta(seconds=int(cfg.NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS))
    stale_jobs = list(
        session.execute(
            select(NewspaperJobOutbox)
            .where(
                NewspaperJobOutbox.status == NewspaperOutboxStatus.DISPATCHED.value,
                NewspaperJobOutbox.dispatched_at.is_not(None),
                NewspaperJobOutbox.dispatched_at < stale_cutoff,
            )
            .with_for_update(skip_locked=True)
        ).scalars().all()
    )

    for job in stale_jobs:
        page = session.get(NewspaperPage, job.page_id)
        if page is None:
            job.status = NewspaperOutboxStatus.FAILED.value
            job.processed_at = curr_now
            job.last_error = "Missing page during stale dispatch sweep."
            stale_dispatches_failed += 1
            continue

        if page.status == NewspaperPageStatus.COMPLETED.value:
            job.status = NewspaperOutboxStatus.PROCESSED.value
            job.processed_at = curr_now
            job.last_error = None
            stale_dispatches_reconciled += 1
            continue

        if page.status == NewspaperPageStatus.FAILED.value:
            job.status = NewspaperOutboxStatus.FAILED.value
            job.processed_at = curr_now
            job.last_error = page.last_error
            stale_dispatches_reconciled += 1
            continue

        if page.status == NewspaperPageStatus.PROCESSING.value:
            # Worker is actively processing (or handled cleanly by block 1 if expired)
            continue

        # Page still PENDING / QUEUED / RETRY_ELIGIBLE past stale dispatch threshold
        if job.attempts < cfg.NEWSPAPER_OCR_MAX_ATTEMPTS:
            job.status = NewspaperOutboxStatus.PENDING.value
            job.available_at = curr_now
            job.last_error = "STALE_DISPATCH_RECOVERED: Re-armed after unstarted dispatch window."
            stale_dispatches_requeued += 1
        else:
            locked_page = session.execute(
                select(NewspaperPage)
                .where(
                    NewspaperPage.id == job.page_id,
                    NewspaperPage.status.in_(
                        [
                            NewspaperPageStatus.PENDING.value,
                            NewspaperPageStatus.QUEUED.value,
                            NewspaperPageStatus.RETRY_ELIGIBLE.value,
                        ]
                    ),
                )
                .with_for_update(skip_locked=True)
            ).scalar_one_or_none()
            if locked_page is None:
                continue
            err_msg = "STALE_DISPATCH_EXHAUSTED: Exceeded max dispatch attempts without worker start."
            job.status = NewspaperOutboxStatus.FAILED.value
            job.processed_at = curr_now
            job.last_error = err_msg
            locked_page.status = NewspaperPageStatus.FAILED.value
            locked_page.last_error = err_msg
            touched_editions.add(locked_page.edition_id)
            stale_dispatches_failed += 1

    session.flush()
    for ed_id in sorted(touched_editions):
        refresh_edition_status(session, ed_id)

    session.flush()
    return RecoverySummary(
        expired_leases_requeued=expired_leases_requeued,
        expired_leases_failed=expired_leases_failed,
        stale_dispatches_requeued=stale_dispatches_requeued,
        stale_dispatches_reconciled=stale_dispatches_reconciled,
        stale_dispatches_failed=stale_dispatches_failed,
    )


def rerun_failed_page(
    session: Session,
    page_id: uuid.UUID,
    *,
    reset_attempts: bool = True,
    settings: Optional[Settings] = None,
    now: Optional[datetime] = None,
) -> NewspaperJobOutbox:
    """Requeue an individual FAILED page without reacquiring its parent edition or sibling pages."""
    require_newspaper_pipeline_enabled(settings)
    curr_now = _utc_now(now)

    page = session.execute(
        select(NewspaperPage).where(NewspaperPage.id == page_id).with_for_update()
    ).scalar_one_or_none()
    if page is None:
        raise ValueError(f"NewspaperPage {page_id} not found.")
    if page.status == NewspaperPageStatus.COMPLETED.value:
        raise ValueError(f"NewspaperPage {page_id} is already COMPLETED.")
    if page.status == NewspaperPageStatus.PROCESSING.value:
        raise ValueError(f"NewspaperPage {page_id} currently has an active PROCESSING claim.")

    page.status = NewspaperPageStatus.RETRY_ELIGIBLE.value
    if reset_attempts:
        page.attempt_count = 0
    page.claim_token = None
    page.worker_id = None
    page.claimed_at = None
    page.lease_expires_at = None
    page.last_error = None

    job = enqueue_outbox_job(
        session,
        edition_id=page.edition_id,
        page_id=page.id,
        job_type="PAGE_OCR_MANUAL_RERUN",
        payload={
            "edition_id": str(page.edition_id),
            "page_id": str(page.id),
            "page_number": page.page_number,
        },
        available_at=curr_now,
    )
    refresh_edition_status(session, page.edition_id)
    session.flush()
    return job
