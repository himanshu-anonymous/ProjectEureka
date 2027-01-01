"""Phase 4A verification suite (Levels 1-4) for Newspaper Asynchronous Processing Foundation.

Covers:
- Level 1: DeterministicMockOCREngine success/retryable/permanent behaviors, NFC normalization,
           backoff calculation, feature-flag fail-closed guards, Celery queue/route isolation,
           and zero ML/OCR dependency imports.
- Level 2: Disposable PostgreSQL 16 (port 5433) integration: concurrent SKIP LOCKED outbox
           claiming across two independent sessions, concurrent page claim locking,
           crash-window recovery (publish-without-ack & stale DISPATCHED), lease renewal,
           claim_token CAS stale-worker rejection, PDF-origin zero-asset-fabrication check,
           and Celery task entrypoints.
- Level 4 (E2E Simulation per Section 10): Full 5-page edition lifecycle through dispatch,
           success, transient failure -> retry -> success, permanent failure, duplicate delivery,
           expired worker lease recovery + stale overwrite rejection, PARTIAL_FAILURE isolation,
           and single-page rerun without reacquiring edition -> COMPLETED.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest
from alembic import command
from alembic.config import Config
from celery.exceptions import Retry
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.models.orm import OutboxEvent
from eureka.newspaper import (
    BaseOCREngine,
    DeterministicMockOCREngine,
    DirectUploadAdapter,
    LocalNewspaperStorage,
    MOCK_TEXT_BANNER,
    MockPageBehavior,
    NewspaperAcquisitionService,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperJobOutbox,
    NewspaperOutboxDispatcher,
    NewspaperOutboxStatus,
    NewspaperPage,
    NewspaperPageProcessor,
    NewspaperPageStatus,
    NonRetryableOCRError,
    OCRPageResult,
    PageProcessingRequest,
    RetryableOCRError,
    compute_sha256_bytes,
    normalize_ocr_result,
    recover_expired_leases_and_dispatches,
    rerun_failed_page,
)
from eureka.newspaper.processing import PageProcessOutcome, compute_retry_delay_seconds
from eureka.newspaper.tasks import (
    dispatch_newspaper_outbox_task,
    process_newspaper_page_task,
    recover_newspaper_leases_task,
)

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")


def test_broker_delivery_retries_when_dispatch_transaction_holds_page_lock(tmp_path, monkeypatch):
    page_id = uuid.uuid4()
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_PDF_RENDER_ENABLED=False,
                   NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=False)
    storage = LocalNewspaperStorage(tmp_path)

    @contextmanager
    def session_context():
        yield None

    monkeypatch.setattr(NewspaperPageProcessor, "claim_page", lambda *args, **kwargs: (
        None, None, PageProcessOutcome(page_id=page_id, outcome="skipped", reason="concurrent_claim_in_progress"),
    ))
    retry_calls = []

    def retry(**kwargs):
        retry_calls.append(kwargs)
        raise Retry()

    monkeypatch.setattr(process_newspaper_page_task, "retry", retry)
    task_args = dict(session_factory=session_context, storage=storage,
                     engine=DeterministicMockOCREngine(), settings=cfg)
    assert process_newspaper_page_task.run(str(page_id), **task_args)["status"] == "skipped"
    process_newspaper_page_task.push_request(called_directly=False, retries=0)
    try:
        with pytest.raises(Retry):
            process_newspaper_page_task.run(str(page_id), **task_args)
    finally:
        process_newspaper_page_task.pop_request()
    assert retry_calls == [{"countdown": 1, "max_retries": 5}]


def _make_synthetic_pdf(page_count: int = 5) -> bytes:
    leaf_objs = b"\n".join(
        f"{i + 3} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj".encode("ascii")
        for i in range(max(page_count, 1))
    )
    return (
        b"%PDF-1.7\n"
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        + f"2 0 obj\n<< /Type /Pages /Count {page_count} >>\nendobj\n".encode("ascii")
        + leaf_objs
        + b"\n%%EOF\n"
    )


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def pg16_engine():
    """Connect strictly to disposable PostgreSQL 16 (port 5433); never SQLite or port 5432."""
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 Phase 4A tests.")
    valid_url = validate_strict_migration_target(RAW_TEST_URL)
    engine = None
    try:
        engine = create_engine(valid_url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        if engine is not None:
            engine.dispose()
        pytest.skip(f"PostgreSQL 16 disposable DB unreachable at {get_sanitized_url(valid_url)}: {type(exc).__name__}")

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", valid_url)
    command.upgrade(cfg, "head")
    try:
        yield engine
    finally:
        if engine is not None:
            engine.dispose()


def _register_test_edition(
    session: Session,
    storage: LocalNewspaperStorage,
    settings: Settings,
    *,
    page_count: int = 3,
    edition_code: str = "mumbai-main",
):
    pdf_bytes = _make_synthetic_pdf(page_count=page_count)
    pub_code = f"loksatta_p4a_{uuid.uuid4().hex[:8]}"
    bundle = DirectUploadAdapter().acquire(
        publication_code=pub_code,
        publication_name=f"Loksatta {pub_code}",
        edition_code=edition_code,
        publish_date=date(2026, 12, 14),
        filename=f"{pub_code}.pdf",
        payload=pdf_bytes,
    )
    service = NewspaperAcquisitionService(settings=settings)
    outcome = service.register_bundle(session, storage, bundle)
    session.commit()
    return outcome, pdf_bytes


# ---------------------------------------------------------------------------
# LEVEL 1: Unit Tests (Mock OCR Engine, Normalization, Retries & Celery Isolation)
# ---------------------------------------------------------------------------


def test_l1_mock_ocr_engine_success_failures_and_nfc_normalization() -> None:
    req = PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=1,
        publication_code="loksatta",
        edition_code="mumbai",
        publish_date=date(2026, 12, 14),
        original_asset_key="originals/loksatta/2026/12/14/mumbai/abc.pdf",
        original_sha256="a" * 64,
        attempt_number=1,
    )

    engine = DeterministicMockOCREngine(
        attempt_behaviors={
            (2, 1): MockPageBehavior(action="retryable_error", error_code="SIM_TIMEOUT"),
            (2, 2): MockPageBehavior(
                action="success",
                text="\u0958 e\u0301",  # Singleton \u0958 + decomposed accent -> NFC canonicalizes both
                extraction_method=NewspaperExtractionMethod.OCR,
                confidence=0.95,
            ),
            (3, 1): MockPageBehavior(action="non_retryable_error", error_code="CORRUPT_PAGE"),
        }
    )
    assert isinstance(engine, BaseOCREngine)

    res1 = engine.process_page(req)
    assert res1.engine_name == "deterministic_mock_ocr"
    assert res1.extraction_method == NewspaperExtractionMethod.MOCK
    assert MOCK_TEXT_BANNER in res1.extracted_text
    assert res1.diagnostics["is_mock"] is True

    # Page 2 attempt 1 -> retryable; attempt 2 -> NFC normalized OCR result
    req_p2_a1 = PageProcessingRequest(**{**req.__dict__, "page_number": 2, "attempt_number": 1})
    with pytest.raises(RetryableOCRError) as exc_retry:
        engine.process_page(req_p2_a1)
    assert exc_retry.value.error_code == "SIM_TIMEOUT"

    req_p2_a2 = PageProcessingRequest(**{**req.__dict__, "page_number": 2, "attempt_number": 2})
    res2 = engine.process_page(req_p2_a2)
    assert res2.extraction_method == NewspaperExtractionMethod.OCR
    assert res2.extracted_text == "\u0915\u093c \u00e9"  # NFC canonical form

    # Page 3 -> permanent error
    req_p3 = PageProcessingRequest(**{**req.__dict__, "page_number": 3, "attempt_number": 1})
    with pytest.raises(NonRetryableOCRError) as exc_perm:
        engine.process_page(req_p3)
    assert exc_perm.value.error_code == "CORRUPT_PAGE"

    # Reject out-of-range confidence
    with pytest.raises(NonRetryableOCRError, match="confidence"):
        normalize_ocr_result(
            OCRPageResult(
                engine_name="deterministic_mock_ocr",
                engine_version="mock-v1",
                extraction_method=NewspaperExtractionMethod.MOCK,
                extracted_text="ok",
                confidence=1.4,
            )
        )


def test_l1_backoff_feature_flag_and_celery_queue_isolation() -> None:
    assert compute_retry_delay_seconds(1, base_seconds=15) == 15
    assert compute_retry_delay_seconds(2, base_seconds=15) == 30
    assert compute_retry_delay_seconds(3, base_seconds=15) == 60
    assert compute_retry_delay_seconds(2, base_seconds=15, override_seconds=7) == 7

    # Feature flag disabled -> Celery tasks safely no-op without DB calls
    disabled_cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=False)
    assert dispatch_newspaper_outbox_task.run(settings=disabled_cfg)["status"] == "disabled"
    assert process_newspaper_page_task.run(str(uuid.uuid4()), settings=disabled_cfg)["status"] == "disabled"
    assert recover_newspaper_leases_task.run(settings=disabled_cfg)["status"] == "disabled"

    # Celery queue & route isolation checks
    queue_names = {q.name for q in (celery_app.conf.task_queues or ())}
    assert {"default", "quad_ingestion", "irf_binding", "processor", "outbox", "newspaper_ocr"}.issubset(queue_names)

    routes = celery_app.conf.task_routes or {}
    assert routes["eureka.newspaper.tasks.*"]["queue"] == "newspaper_ocr"
    for pattern, cfg in routes.items():
        if not pattern.startswith("eureka.newspaper."):
            assert cfg.get("queue") != "newspaper_ocr"

    beat = celery_app.conf.beat_schedule or {}
    assert beat["dispatch-newspaper-outbox-every-5s"]["options"]["queue"] == "newspaper_ocr"
    assert beat["recover-newspaper-leases-every-30s"]["options"]["queue"] == "newspaper_ocr"
    assert "poll-outbox-events-every-5s" in beat

    # Zero production OCR/PDF ML packages loaded in worker modules
    for mod in ["fitz", "pymupdf", "paddleocr", "paddle", "pytesseract"]:
        assert mod not in sys.modules

    # Zero externally accessible HTTP upload routes exposed
    from eureka.api.main import app

    assert not any("newspaper" in getattr(r, "path", "").lower() for r in app.routes)


# ---------------------------------------------------------------------------
# LEVEL 2: PostgreSQL 16 Concurrency, Crash Window, CAS & Asset Verification
# ---------------------------------------------------------------------------


def test_l2_concurrent_skip_locked_outbox_and_page_claim(pg16_engine, tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "l2_concurrent")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    with Session(pg16_engine) as setup_sess:
        outcome, _ = _register_test_edition(setup_sess, storage, cfg, page_count=4)

    dispatcher = NewspaperOutboxDispatcher()
    now = datetime.now(timezone.utc)
    published_batches: Tuple[List[uuid.UUID], List[uuid.UUID]] = ([], [])

    # Two concurrent PG16 transactions claiming 2 jobs each -> SKIP LOCKED guarantees disjoint batches!
    with Session(pg16_engine) as s1, Session(pg16_engine) as s2:
        sum1 = dispatcher.dispatch_pending_jobs(
            s1,
            batch_size=2,
            edition_id=outcome.edition_id,
            settings=cfg,
            now=now,
            publisher=lambda j, tid: (published_batches[0].append(j.page_id) or tid),
        )
        sum2 = dispatcher.dispatch_pending_jobs(
            s2,
            batch_size=2,
            edition_id=outcome.edition_id,
            settings=cfg,
            now=now,
            publisher=lambda j, tid: (published_batches[1].append(j.page_id) or tid),
        )
        s1.commit()
        s2.commit()

    assert sum1.dispatched_jobs == 2 and sum2.dispatched_jobs == 2
    assert set(published_batches[0]).isdisjoint(set(published_batches[1]))
    assert len(set(published_batches[0]) | set(published_batches[1])) == 4

    # Concurrent page claim on the same page_id: second worker skips while first holds lock & after commit
    target_page_id = published_batches[0][0]
    processor = NewspaperPageProcessor()
    with Session(pg16_engine) as s_lock, Session(pg16_engine) as s_race:
        req1, tok1, early1 = processor.claim_page(
            s_lock, page_id=target_page_id, worker_id="worker-lock-1", settings=cfg, now=now
        )
        assert early1 is None and req1 is not None and tok1 is not None
        # While s_lock holds uncommitted FOR UPDATE row lock, s_race skips cleanly via SKIP LOCKED
        req2, tok2, early2 = processor.claim_page(
            s_race, page_id=target_page_id, worker_id="worker-lock-2", settings=cfg, now=now
        )
        assert req2 is None and tok2 is None and early2 is not None
        assert early2.outcome == "skipped" and early2.reason == "concurrent_claim_in_progress"
        s_lock.commit()

    # After s_lock commits active lease, duplicate delivery sees active_lease
    with Session(pg16_engine) as s_dup:
        _, _, early_dup = processor.claim_page(
            s_dup, page_id=target_page_id, worker_id="worker-dup", settings=cfg, now=now
        )
        assert early_dup is not None and early_dup.reason == "active_lease"


def test_l2_crash_window_recovery_lease_renewal_and_zero_fabricated_assets(pg16_engine, tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "l2_recovery")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_LEASE_SECONDS=60,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OUTBOX_RETRY_BASE_SECONDS=10,
        NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS=30,
        NEWSPAPER_PDF_RENDER_ENABLED=False,
        NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=False,
    )
    with Session(pg16_engine) as s:
        outcome, _ = _register_test_edition(s, storage, cfg, page_count=2)
        pages = list(
            s.execute(
                select(NewspaperPage)
                .where(NewspaperPage.edition_id == outcome.edition_id)
                .order_by(NewspaperPage.page_number.asc())
            ).scalars().all()
        )
        p1_id, p2_id = pages[0].id, pages[1].id

    t0 = datetime.now(timezone.utc)
    dispatcher = NewspaperOutboxDispatcher()
    processor = NewspaperPageProcessor()
    mock_engine = DeterministicMockOCREngine()

    # Case A: Broker publish failure increments outbox attempt & reschedules backoff without crashing
    with Session(pg16_engine) as s:
        def _failing_pub(job, tid):
            raise ConnectionError("Redis unavailable")

        fail_sum = dispatcher.dispatch_pending_jobs(
            s, publisher=_failing_pub, batch_size=1, edition_id=outcome.edition_id, settings=cfg, now=t0
        )
        assert fail_sum.requeued_with_backoff == 1
        s.commit()

    # Case B: Commit DISPATCHED, simulate crash BEFORE worker executes -> stale dispatch recovery re-arms job
    with Session(pg16_engine) as s:
        ok_sum = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: tid,
            batch_size=2,
            edition_id=outcome.edition_id,
            settings=cfg,
            now=t0 + timedelta(seconds=15),
        )
        assert ok_sum.dispatched_jobs == 2
        s.commit()

    with Session(pg16_engine) as s:
        # Advance past stale dispatch threshold (30s)
        rec = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=60))
        assert rec.stale_dispatches_requeued >= 1
        s.commit()

    # Worker claims p1 and renews its lease -> recovery at t0+100s MUST preserve active renewed page
    with Session(pg16_engine) as s:
        req1, tok1, _ = processor.claim_page(s, page_id=p1_id, worker_id="w-renew", settings=cfg, lease_seconds=30, now=t0 + timedelta(seconds=65))
        assert req1 is not None and tok1 is not None
        assert processor.renew_lease(s, page_id=p1_id, claim_token=tok1, lease_seconds=90, now=t0 + timedelta(seconds=80)) is True
        rec2 = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=100))
        assert rec2.expired_leases_requeued == 0  # Active renewed page untouched!
        # Persist success and confirm PDF-origin page kept rendered_image_key=None (no fake PNG fabricated)
        processor.verify_available_assets(storage, req1)
        res = mock_engine.process_page(req1)
        persisted = processor.persist_success(
            s, page_id=p1_id, edition_id=outcome.edition_id, claim_token=tok1, result=res, now=t0 + timedelta(seconds=101)
        )
        assert persisted.outcome == "completed"
        p1_row = s.get(NewspaperPage, p1_id)
        assert p1_row is not None and p1_row.rendered_image_key is None
        assert storage.verify_integrity(outcome.original_asset_key, outcome.original_sha256)
        s.commit()

    # Celery task direct entrypoint execution against live PG16 session factory for p2
    @contextmanager
    def _pg_ctx():
        with Session(pg16_engine) as sess:
            try:
                yield sess
                sess.commit()
            except Exception:
                sess.rollback()
                raise

    with Session(pg16_engine) as s:
        p2_job = s.execute(select(NewspaperJobOutbox).where(NewspaperJobOutbox.page_id == p2_id)).scalar_one()
        p2_job_id = str(p2_job.id)

    task_res = process_newspaper_page_task.run(
        str(p2_id),
        job_id=p2_job_id,
        session_factory=_pg_ctx,
        storage=storage,
        engine=mock_engine,
        settings=cfg,
    )
    assert task_res["status"] == "completed"
    assert task_res["edition_status"] == NewspaperEditionStatus.COMPLETED.value


# ---------------------------------------------------------------------------
# LEVEL 4 (Section 10): Full End-to-End 5-Page Simulation Workflow
# ---------------------------------------------------------------------------


def test_l4_full_five_page_e2e_simulation_retries_leases_partial_failure_and_rerun(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Executes all 10 steps of Phase 4A Section 10 E2E simulation on live PG16 + Mock OCR."""
    storage = LocalNewspaperStorage(tmp_path / "l4_e2e")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_LEASE_SECONDS=45,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=10,
    )
    dispatcher = NewspaperOutboxDispatcher()
    processor = NewspaperPageProcessor()

    # 1-2. Register 5-page edition & verify 5 pending outbox jobs + 0 Neo4j outbox_events writes
    with Session(pg16_engine) as s:
        neo4j_before = s.execute(select(func.count(OutboxEvent.id))).scalar_one()
        outcome, _ = _register_test_edition(s, storage, cfg, page_count=5, edition_code="nagpur-e2e")
        assert outcome.page_count == 5 and outcome.outbox_jobs_created == 5
        pages = {
            p.page_number: p.id
            for p in s.execute(
                select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)
            ).scalars().all()
        }

    t0 = datetime.now(timezone.utc) + timedelta(seconds=1)

    # Simulated broker inbox collecting (page_id, job_id) messages dispatched to newspaper_ocr
    broker_inbox: List[Tuple[uuid.UUID, uuid.UUID]] = []

    def _capture_publish(job: NewspaperJobOutbox, task_id: str) -> str:
        broker_inbox.append((job.page_id, job.id))
        return task_id

    # 3. Dispatch initial 5 pending jobs
    with Session(pg16_engine) as s:
        d_sum = dispatcher.dispatch_pending_jobs(
            s, publisher=_capture_publish, batch_size=10, edition_id=outcome.edition_id, settings=cfg, now=t0
        )
        assert d_sum.dispatched_jobs == 5
        s.commit()

    # Program Mock OCR:
    # - Pages 1, 4, 5 succeed normally
    # - Page 2 fails transiently on Attempt 1, succeeds on Attempt 2
    # - Page 3 fails permanently (non-retryable)
    mock_engine = DeterministicMockOCREngine(
        page_behaviors={
            3: MockPageBehavior(action="non_retryable_error", error_code="SIM_BAD_PDF_PAGE"),
        },
        attempt_behaviors={
            (2, 1): MockPageBehavior(action="retryable_error", error_code="SIM_TRANSIENT_BUSY"),
        },
    )

    jobs_by_page = {pid: jid for pid, jid in broker_inbox}

    # 4. Process successful Pages 1 & 4; 5. Page 2 transient failure; 6. Page 3 permanent failure
    with Session(pg16_engine) as s:
        r1 = processor.process_page(s, storage, mock_engine, page_id=pages[1], job_id=jobs_by_page[pages[1]], settings=cfg, claim_now=t0 + timedelta(seconds=1))
        r4 = processor.process_page(s, storage, mock_engine, page_id=pages[4], job_id=jobs_by_page[pages[4]], settings=cfg, claim_now=t0 + timedelta(seconds=2))
        r2_fail = processor.process_page(s, storage, mock_engine, page_id=pages[2], job_id=jobs_by_page[pages[2]], settings=cfg, claim_now=t0 + timedelta(seconds=3))
        r3_perm = processor.process_page(s, storage, mock_engine, page_id=pages[3], job_id=jobs_by_page[pages[3]], settings=cfg, claim_now=t0 + timedelta(seconds=4))
        assert r1.outcome == "completed" and r4.outcome == "completed"
        assert r2_fail.outcome == "retry_scheduled" and r2_fail.next_outbox_job_id is not None
        assert r3_perm.outcome == "failed"
        s.commit()

    # Retry Page 2 after backoff window elapses -> Attempt 2 succeeds!
    broker_retry: List[Tuple[uuid.UUID, uuid.UUID]] = []
    with Session(pg16_engine) as s:
        # Before backoff (+5s): not yet dispatched
        assert (
            dispatcher.dispatch_pending_jobs(
                s, publisher=lambda j, t: t, edition_id=outcome.edition_id, settings=cfg, now=t0 + timedelta(seconds=5)
            ).dispatched_jobs
            == 0
        )
        # After backoff (+20s): dispatches & succeeds
        d_retry = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, t: (broker_retry.append((j.page_id, j.id)) or t),
            edition_id=outcome.edition_id,
            settings=cfg,
            now=t0 + timedelta(seconds=20),
        )
        assert d_retry.dispatched_jobs == 1
        r2_ok = processor.process_page(
            s, storage, mock_engine, page_id=pages[2], job_id=broker_retry[0][1], settings=cfg, claim_now=t0 + timedelta(seconds=21)
        )
        assert r2_ok.outcome == "completed" and r2_ok.attempt_count == 2
        s.commit()

    # 7. Simulate duplicate delivery on completed Page 1 -> idempotent skip, attempt_count preserved
    with Session(pg16_engine) as s:
        dup_r1 = processor.process_page(
            s, storage, mock_engine, page_id=pages[1], job_id=jobs_by_page[pages[1]], settings=cfg, claim_now=t0 + timedelta(seconds=22)
        )
        assert dup_r1.outcome == "skipped" and dup_r1.reason == "already_completed"
        assert s.get(NewspaperPage, pages[1]).attempt_count == 1  # unchanged

    # 8. Simulate expired worker lease on Page 5 + stale overwrite rejection
    with Session(pg16_engine) as s:
        req5_stale, tok5_stale, _ = processor.claim_page(
            s, page_id=pages[5], worker_id="worker-stalled", settings=cfg, lease_seconds=30, now=t0 + timedelta(seconds=25)
        )
        assert req5_stale is not None and tok5_stale is not None
        s.commit()

    with Session(pg16_engine) as s:
        # Lease expired at +55s; recovery runs at +70s
        rec = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=70))
        assert rec.expired_leases_requeued == 1
        p5_recovered: List[Tuple[uuid.UUID, uuid.UUID]] = []
        dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, t: (p5_recovered.append((j.page_id, j.id)) or t),
            edition_id=outcome.edition_id,
            settings=cfg,
            now=t0 + timedelta(seconds=71),
        )
        r5_new = processor.process_page(
            s, storage, mock_engine, page_id=pages[5], job_id=p5_recovered[0][1], settings=cfg, claim_now=t0 + timedelta(seconds=72)
        )
        assert r5_new.outcome == "completed"
        winner_text = s.get(NewspaperPage, pages[5]).ocr_text

        # Stalled original worker wakes up and tries to overwrite with stale token -> discarded!
        stale_res = OCRPageResult(
            engine_name="deterministic_mock_ocr",
            engine_version="mock-phase4a-v1",
            extraction_method=NewspaperExtractionMethod.MOCK,
            extracted_text="STALE_OVERWRITE_MUST_BE_REJECTED",
            confidence=0.1,
        )
        stale_out = processor.persist_success(
            s,
            page_id=pages[5],
            edition_id=outcome.edition_id,
            claim_token=tok5_stale,
            result=stale_res,
            now=t0 + timedelta(seconds=75),
        )
        assert stale_out.outcome == "stale_claim"
        assert s.get(NewspaperPage, pages[5]).ocr_text == winner_text
        s.commit()

    # 9. Verify Pages 1, 2, 4, 5 stay COMPLETED while Page 3 is FAILED -> Edition is PARTIAL_FAILURE
    with Session(pg16_engine) as s:
        ed = s.get(NewspaperEdition, outcome.edition_id)
        assert ed is not None and ed.status == NewspaperEditionStatus.PARTIAL_FAILURE.value
        for pno in (1, 2, 4, 5):
            assert s.get(NewspaperPage, pages[pno]).status == NewspaperPageStatus.COMPLETED.value
        assert s.get(NewspaperPage, pages[3]).status == NewspaperPageStatus.FAILED.value

        # 10. Rerun single FAILED Page 3 without reacquiring the edition -> succeeds -> Edition COMPLETED!
        rerun_job = rerun_failed_page(s, pages[3], settings=cfg, now=t0 + timedelta(seconds=80))
        d_rerun = dispatcher.dispatch_pending_jobs(
            s, publisher=lambda j, t: t, edition_id=outcome.edition_id, settings=cfg, now=t0 + timedelta(seconds=81)
        )
        assert d_rerun.dispatched_jobs == 1
        r3_fixed = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),  # Fixed OCR run
            page_id=pages[3],
            job_id=rerun_job.id,
            settings=cfg,
            claim_now=t0 + timedelta(seconds=82),
        )
        assert r3_fixed.outcome == "completed"
        assert r3_fixed.edition_status == NewspaperEditionStatus.COMPLETED.value
        neo4j_after = s.execute(select(func.count(OutboxEvent.id))).scalar_one()
        assert neo4j_after == neo4j_before
        s.commit()


def test_l1_docker_compose_validates_cleanly_with_isolated_newspaper_worker() -> None:
    compose_path = Path(__file__).resolve().parent.parent / "docker-compose.yml"
    try:
        proc = subprocess.run(
            ["docker", "compose", "-f", str(compose_path), "config", "--quiet"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except FileNotFoundError:
        pytest.skip("docker CLI not available in environment")
    assert proc.returncode == 0, f"docker compose config failed: {proc.stderr}"
