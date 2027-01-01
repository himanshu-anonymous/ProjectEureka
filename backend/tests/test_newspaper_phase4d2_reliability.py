"""Phase 4D.2 verification suite: Backend Reliability, Bounded Lease Renewal & Concurrency.

Covers:
- Level 1 (Unit & SQLite, runs unconditionally without external PG16/Redis):
  * BoundedLeaseRenewer / make_lease_renewer: claim-scoped extension, max_extensions cap,
    max_total_seconds wall-clock cap, min_interval_seconds throttling, and thread safety.
  * execute_page_extraction / process_page integration with lease_renewer:
    - Post-render renewal and progress-hook renewal between OCR tiles
    - Stale lease detection raising StaleClaimError (subclass of StaleRenderClaimError)
    - Renewal cap exhaustion raising RetryableOCRError(LEASE_RENEWAL_CAP_EXCEEDED) -> clean retry
    - Backwards compatibility with BaseOCREngine subclasses lacking `progress_callback`
  * Stale asset safety in rendering.py: orphan cleanup deletes only the stale worker's newly
    written PNG, never touches winner PNGs, and cleanup errors never mask StaleRenderClaimError.
  * Retry exhaustion across NEWSPAPER_OCR_MAX_ATTEMPTS -> terminal FAILED page/outbox/edition.
  * Monotonic dispatch_pending_jobs & refresh_edition_status(lock_edition=False) never regress
    PROCESSING/COMPLETED/PARTIAL_FAILURE/FAILED back to QUEUED or REGISTERED, while advancing
    REGISTERED -> QUEUED; plus autoflush=False recovery transition to FAILED.
- Level 2 (Disposable PG16 port 5433 gated on `EUREKA_TEST_DB_URL` via `pg16_engine`):
  * Two sibling pages completing simultaneously across real threads (`threading.Barrier`)
  * Concurrent `dispatch_pending_jobs` vs page completion (zero deadlock, zero status regression)
  * Concurrent + post-completion duplicate job delivery idempotency (no double attempt_count)
  * Broker publish failure -> exponential backoff requeue -> successful dispatch recovery
  * OCR failure after rendering -> retry reuses verified PNG without re-rendering
  * Expired claim recovery + stale worker late render/renew/write isolation -> PARTIAL_FAILURE
    -> manual single-page rerun -> COMPLETED
"""

from __future__ import annotations

import os
import struct
import threading
import uuid
import zlib
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.newspaper import (
    BaseOCREngine,
    DeterministicMockOCREngine,
    DirectUploadAdapter,
    LocalNewspaperStorage,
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
    NewspaperPageRenderer,
    NewspaperPageStatus,
    NewspaperPublication,
    NonRetryableOCRError,
    OCRPageResult,
    PDFRenderConfig,
    PageProcessingRequest,
    RenderedBitmap,
    RenderedPageAsset,
    RetryableOCRError,
    StaleRenderClaimError,
    compute_sha256_bytes,
    recover_expired_leases_and_dispatches,
    refresh_edition_status,
    rerun_failed_page,
)
from eureka.newspaper.processing import BoundedLeaseRenewer, StaleClaimError
from eureka.newspaper.repositories import (
    create_edition,
    create_page,
    enqueue_outbox_job,
    get_or_create_publication,
)

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")


def _make_png_bytes(width: int = 32, height: int = 48) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + (b"\x10\x20\x30" * width) for _ in range(height))
    idat = zlib.compress(raw)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_synthetic_pdf(page_count: int = 2) -> bytes:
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


class _CountingStubRenderBackend:
    """Deterministic stub PDFRenderBackend counting renders per page."""

    renderer_name = "stub_phase4d2_render"

    def __init__(self, *, width_px: int = 120, height_px: int = 180) -> None:
        self.width_px = width_px
        self.height_px = height_px
        self.calls: List[int] = []
        self._lock = threading.Lock()

    def render_page(self, pdf_bytes: bytes, page_number: int, config: PDFRenderConfig) -> RenderedBitmap:
        with self._lock:
            self.calls.append(page_number)
        return RenderedBitmap(
            png_bytes=_make_png_bytes(self.width_px, self.height_px),
            width_px=self.width_px,
            height_px=self.height_px,
            page_number=page_number,
            page_count=2,
            effective_dpi=float(config.dpi),
            downscaled=False,
            renderer_name=self.renderer_name,
            renderer_version="stub-4d2-1.0",
        )


class _TiledProgressEngine(BaseOCREngine):
    """Test engine simulating multi-tile OCR emitting progress_callback hooks between tiles."""

    engine_name = "tiled_progress_test_engine"
    engine_version = "tiled-test-v1"
    default_extraction_method = NewspaperExtractionMethod.OCR

    def __init__(
        self,
        *,
        tile_count: int = 4,
        on_tile: Optional[Callable[[int, PageProcessingRequest], None]] = None,
    ) -> None:
        self.tile_count = tile_count
        self.on_tile = on_tile
        self.tiles_executed: List[int] = []

    def process_page(
        self,
        request: PageProcessingRequest,
        *,
        progress_callback: Optional[Callable[[str], None]] = None,
    ) -> OCRPageResult:
        for idx in range(self.tile_count):
            if self.on_tile is not None:
                self.on_tile(idx, request)
            self.tiles_executed.append(idx)
            if progress_callback is not None:
                progress_callback(f"tile:{idx + 1}/{self.tile_count}")
        return OCRPageResult(
            engine_name=self.engine_name,
            engine_version=self.engine_version,
            extraction_method=NewspaperExtractionMethod.OCR,
            extracted_text=f"मराठी मजकूर पृष्ठ {request.page_number}",
            confidence=0.97,
            diagnostics={"tiles": self.tile_count},
        )


def _new_sqlite_engine():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    tables = [
        NewspaperPublication.__table__,
        NewspaperEdition.__table__,
        NewspaperPage.__table__,
        NewspaperJobOutbox.__table__,
    ]
    NewspaperPublication.metadata.create_all(engine, tables=tables)
    return engine


def _seed_sqlite_edition(
    session: Session,
    storage: LocalNewspaperStorage,
    *,
    page_count: int = 2,
    edition_status: str = NewspaperEditionStatus.QUEUED.value,
    with_outbox: bool = True,
) -> Tuple[NewspaperEdition, List[NewspaperPage], List[NewspaperJobOutbox]]:
    pdf_bytes = _make_synthetic_pdf(page_count=page_count)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    orig_key = f"originals/loksatta/2026/12/19/mumbai/source_{uuid.uuid4().hex[:8]}.pdf"
    storage.store_bytes(orig_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    pub, _ = get_or_create_publication(
        session,
        code=f"loksatta_{uuid.uuid4().hex[:6]}",
        display_name="Loksatta Test",
    )
    ed = create_edition(
        session,
        publication_id=pub.id,
        edition_code="mumbai-main",
        publish_date=date(2026, 12, 19),
        source_type="direct_upload",
        original_asset_key=orig_key,
        original_sha256=pdf_sha,
        expected_page_count=page_count,
        status=edition_status,
    )
    pages: List[NewspaperPage] = []
    jobs: List[NewspaperJobOutbox] = []
    for pno in range(1, page_count + 1):
        pg = create_page(session, edition_id=ed.id, page_number=pno, status=NewspaperPageStatus.PENDING.value)
        pages.append(pg)
        if with_outbox:
            job = enqueue_outbox_job(
                session,
                edition_id=ed.id,
                page_id=pg.id,
                job_type="PAGE_OCR",
                payload={"edition_id": str(ed.id), "page_id": str(pg.id), "page_number": pno},
            )
            jobs.append(job)
    session.commit()
    return ed, pages, jobs


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def pg16_engine():
    """Connect strictly to disposable PostgreSQL 16 (port 5433); never SQLite or port 5432."""
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 Phase 4D.2 concurrency tests.")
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


def _register_pg_edition(
    engine_or_session,
    storage: LocalNewspaperStorage,
    settings: Settings,
    *,
    page_count: int = 2,
    edition_code: str = "mumbai-4d2",
):
    pdf_bytes = _make_synthetic_pdf(page_count=page_count)
    pub_code = f"loksatta_4d2_{uuid.uuid4().hex[:8]}"
    bundle = DirectUploadAdapter().acquire(
        publication_code=pub_code,
        publication_name=f"Loksatta {pub_code}",
        edition_code=edition_code,
        publish_date=date(2026, 12, 19),
        filename=f"{pub_code}.pdf",
        payload=pdf_bytes,
    )
    service = NewspaperAcquisitionService(settings=settings)
    if isinstance(engine_or_session, Session):
        outcome = service.register_bundle(engine_or_session, storage, bundle)
        engine_or_session.commit()
        return outcome
    with Session(engine_or_session) as s:
        outcome = service.register_bundle(s, storage, bundle)
        s.commit()
        return outcome


# ---------------------------------------------------------------------------
# LEVEL 1: Unit / SQLite Reliability, Bounded Lease Renewal & Asset Safety
# ---------------------------------------------------------------------------


def test_l1_bounded_lease_renewer_caps_extensions_wall_time_and_stale_claims(tmp_path: Path) -> None:
    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "l1_lease_store")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    processor = NewspaperPageProcessor()

    with Session(engine) as s:
        _, pages, _ = _seed_sqlite_edition(s, storage, page_count=1)
        page_id = pages[0].id

    t_clock = [datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)]

    with Session(engine) as s:
        req, claim_tok, early = processor.claim_page(
            s, page_id=page_id, worker_id="w-1", settings=cfg, lease_seconds=30, now=t_clock[0]
        )
        assert early is None and req is not None and claim_tok is not None
        s.commit()

    @contextmanager
    def _ctx():
        with Session(engine) as sess:
            try:
                yield sess
                sess.commit()
            except Exception:
                sess.rollback()
                raise

    # 1. Extension count cap (`max_extensions=2`)
    renewer = processor.make_lease_renewer(
        _ctx,
        page_id=page_id,
        claim_token=claim_tok,
        lease_seconds=30,
        max_extensions=2,
        max_total_seconds=120,
        clock=lambda: t_clock[0],
        started_at=t_clock[0],
    )
    assert isinstance(renewer, BoundedLeaseRenewer)
    assert renewer.remaining_extensions == 2

    t_clock[0] += timedelta(seconds=10)
    assert renewer() is True
    assert renewer.extensions_used == 1
    assert renewer.remaining_extensions == 1

    t_clock[0] += timedelta(seconds=10)
    assert renewer() is True
    assert renewer.extensions_used == 2
    assert renewer.remaining_extensions == 0

    # 3rd extension hits max_extensions cap cleanly without hitting DB forever
    t_clock[0] += timedelta(seconds=10)
    assert renewer() is False
    assert renewer.last_stop_reason == "max_extensions_reached"
    assert renewer.extensions_used == 2

    # 2. Wall-clock cap (`max_total_seconds=35` from 12:00:30 -> deadline 12:01:05) clamps TTL and stops past deadline
    wall_renewer = processor.make_lease_renewer(
        _ctx,
        page_id=page_id,
        claim_token=claim_tok,
        lease_seconds=30,
        max_extensions=10,
        max_total_seconds=35,
        clock=lambda: t_clock[0],
        started_at=t_clock[0],
    )
    t_clock[0] += timedelta(seconds=15)  # 12:00:45 (lease still valid until 12:00:50; 20s remaining before 12:01:05)
    assert wall_renewer() is True
    with Session(engine) as s:
        p_row = s.get(NewspaperPage, page_id)
        assert p_row is not None and p_row.lease_expires_at is not None
        assert p_row.lease_expires_at.replace(tzinfo=timezone.utc) == t_clock[0] + timedelta(seconds=20)

    t_clock[0] += timedelta(seconds=20)  # Exactly at wall deadline (12:01:05)
    assert wall_renewer() is False
    assert wall_renewer.last_stop_reason == "max_wall_time_reached"

    # 3. Stale claim_token detection returns False with `claim_lost`
    stale_renewer = processor.make_lease_renewer(
        _ctx,
        page_id=page_id,
        claim_token=uuid.uuid4(),
        lease_seconds=30,
        max_extensions=5,
        clock=lambda: t_clock[0],
        started_at=t_clock[0],
    )
    assert stale_renewer() is False
    assert stale_renewer.last_stop_reason == "claim_lost"

    # 4. Interval throttling skips redundant DB calls while preserving cap checks
    with Session(engine) as s:
        p_row = s.get(NewspaperPage, page_id)
        assert p_row is not None
        p_row.lease_expires_at = t_clock[0] + timedelta(seconds=60)
        s.commit()

    throttled = processor.make_lease_renewer(
        _ctx,
        page_id=page_id,
        claim_token=claim_tok,
        lease_seconds=30,
        max_extensions=2,
        max_total_seconds=120,
        min_interval_seconds=15.0,
        clock=lambda: t_clock[0],
        started_at=t_clock[0],
    )
    assert throttled() is True
    assert throttled.extensions_used == 1
    t_clock[0] += timedelta(seconds=5)  # Within 15s debounce -> skips DB update
    assert throttled() is True
    assert throttled.extensions_used == 1
    t_clock[0] += timedelta(seconds=12)  # Past 15s -> performs 2nd renewal
    assert throttled() is True
    assert throttled.extensions_used == 2


def test_l1_execute_and_process_page_tile_lease_renewal_stale_abort_and_backwards_compat(tmp_path: Path) -> None:
    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "l1_exec_renew")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=5,
    )
    processor = NewspaperPageProcessor()
    renderer = NewspaperPageRenderer(backend=_CountingStubRenderBackend(), config=PDFRenderConfig.from_settings(cfg))

    with Session(engine) as s:
        _, pages, _ = _seed_sqlite_edition(s, storage, page_count=3)
        p1_id, p2_id, p3_id = pages[0].id, pages[1].id, pages[2].id

    # A. Backwards compatibility: engine WITHOUT progress_callback works alongside lease_renewer
    with Session(engine) as s:
        renew_calls = {"count": 0}

        def _count_renewer() -> bool:
            renew_calls["count"] += 1
            return True

        out1 = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=p1_id,
            settings=cfg,
            renderer=renderer,
            lease_renewer=_count_renewer,
        )
        assert out1.outcome == "completed"
        assert renew_calls["count"] == 1  # Post-render checkpoint fired
        s.commit()

    # B. Multi-tile progress hook renews post-render + each tile; stale claim aborts mid-OCR!
    with Session(engine) as s:
        t_base = datetime(2026, 12, 19, 13, 0, 0, tzinfo=timezone.utc)
        req2, tok2, _ = processor.claim_page(
            s, page_id=p2_id, worker_id="w-slow", settings=cfg, lease_seconds=60, now=t_base
        )
        assert req2 is not None and tok2 is not None
        s.commit()

    with Session(engine) as s:
        renewer2 = processor.make_lease_renewer(
            s,
            page_id=p2_id,
            claim_token=tok2,
            lease_seconds=60,
            max_extensions=10,
            clock=lambda: t_base,
            started_at=t_base,
        )

        # Simulate another worker stealing/recovering the claim right after tile 1!
        def _steal_after_tile_1(tile_idx: int, _req: PageProcessingRequest) -> None:
            if tile_idx == 1:
                with Session(engine) as s_other:
                    row = s_other.get(NewspaperPage, p2_id)
                    assert row is not None
                    row.claim_token = uuid.uuid4()
                    s_other.commit()

        tiled_engine = _TiledProgressEngine(tile_count=4, on_tile=_steal_after_tile_1)
        with pytest.raises(StaleClaimError) as stale_exc:
            processor.execute_page_extraction(
                storage,
                req2,
                tiled_engine,
                renderer=renderer,
                on_rendered_asset=lambda asset: processor.persist_rendered_image(
                    s, page_id=p2_id, claim_token=tok2, asset=asset, now=t_base
                ),
                lease_renewer=renewer2,
                settings=cfg,
            )
        assert isinstance(stale_exc.value, StaleRenderClaimError)
        assert tiled_engine.tiles_executed == [0, 1]  # Aborted immediately before tile 2!
        assert renewer2.last_stop_reason == "claim_lost"

    # C. Exhausting max_extensions inside process_page schedules bounded retry (not stuck in PROCESSING!)
    with Session(engine) as s:
        t_cap = datetime(2026, 12, 19, 14, 0, 0, tzinfo=timezone.utc)
        req3, tok3, _ = processor.claim_page(
            s, page_id=p3_id, worker_id="w-cap", settings=cfg, lease_seconds=60, now=t_cap
        )
        assert req3 is not None and tok3 is not None
        cap_renewer = processor.make_lease_renewer(
            s,
            page_id=p3_id,
            claim_token=tok3,
            lease_seconds=60,
            max_extensions=2,  # 1 post-render + 1 tile = 2; tile 2 exceeds cap!
            clock=lambda: t_cap,
            started_at=t_cap,
        )
        with pytest.raises(RetryableOCRError) as cap_exc:
            processor.execute_page_extraction(
                storage,
                req3,
                _TiledProgressEngine(tile_count=4),
                renderer=renderer,
                on_rendered_asset=lambda asset: processor.persist_rendered_image(
                    s, page_id=p3_id, claim_token=tok3, asset=asset, now=t_cap
                ),
                lease_renewer=cap_renewer,
                settings=cfg,
            )
        assert cap_exc.value.error_code == "LEASE_RENEWAL_CAP_EXCEEDED"
        assert cap_renewer.last_stop_reason == "max_extensions_reached"

        fail_out = processor.persist_failure(
            s,
            page_id=p3_id,
            edition_id=req3.edition_id,
            claim_token=tok3,
            attempt_number=req3.attempt_number,
            error=cap_exc.value,
            settings=cfg,
            now=t_cap,
        )
        assert fail_out.outcome == "retry_scheduled"
        assert s.get(NewspaperPage, p3_id).status == NewspaperPageStatus.RETRY_ELIGIBLE.value
        s.commit()


def test_l1_stale_orphan_png_cleanup_preserves_winner_and_never_masks_stale_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = LocalNewspaperStorage(tmp_path / "l1_orphan_store")
    pdf_bytes = _make_synthetic_pdf(page_count=1)
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    orig_key = "originals/loksatta/2026/12/19/mumbai/source_orphan.pdf"
    storage.store_bytes(orig_key, pdf_bytes, expected_sha256=pdf_sha, content_type="application/pdf")

    winner_png = _make_png_bytes(120, 180)
    winner_sha = compute_sha256_bytes(winner_png)
    winner_key = "pages/loksatta/2026/12/19/mumbai/page_0001_winner.png"
    storage.store_bytes(winner_key, winner_png, expected_sha256=winner_sha, content_type="image/png")

    renderer = NewspaperPageRenderer(backend=_CountingStubRenderBackend(width_px=120, height_px=180))
    stale_req = PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=1,
        publication_code="loksatta",
        edition_code="mumbai",
        publish_date=date(2026, 12, 19),
        original_asset_key=orig_key,
        original_sha256=pdf_sha,
    )

    orphan_keys: List[str] = []

    def _reject_and_record(asset: RenderedPageAsset) -> bool:
        orphan_keys.append(asset.asset_key)
        assert asset.asset_key != winner_key
        assert storage.exists(asset.asset_key)
        return False

    with pytest.raises(StaleRenderClaimError):
        renderer.ensure_page_rendered(storage, stale_req, on_rendered_asset=_reject_and_record)

    assert len(orphan_keys) == 1
    assert not storage.exists(orphan_keys[0])
    assert storage.read_bytes(winner_key, expected_sha256=winner_sha) == winner_png

    # Even if cleanup raises PermissionError on OS lock, StaleRenderClaimError is NOT masked
    monkeypatch.setattr(storage, "cleanup_orphans", lambda _keys: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(StaleRenderClaimError):
        renderer.ensure_page_rendered(storage, stale_req, on_rendered_asset=lambda _a: False)


def test_l1_retry_exhaustion_transitions_to_terminal_failed_and_autoflush_false_recovery(tmp_path: Path) -> None:
    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "l1_retry_exhaust")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=5,
        NEWSPAPER_OCR_LEASE_SECONDS=30,
    )
    processor = NewspaperPageProcessor()
    dispatcher = NewspaperOutboxDispatcher()

    with Session(engine) as s:
        ed, pages, _ = _seed_sqlite_edition(s, storage, page_count=1)
        ed_id, page_id = ed.id, pages[0].id

    failing_engine = DeterministicMockOCREngine(
        page_behaviors={1: MockPageBehavior(action="retryable_error", error_code="TRANSIENT_GPU_OOM")}
    )
    t0 = datetime.now(timezone.utc) + timedelta(seconds=5)

    # Attempts 1 and 2 -> RETRY_ELIGIBLE; Attempt 3 -> terminal FAILED
    for idx, expected_outcome in enumerate(("retry_scheduled", "retry_scheduled", "failed"), start=1):
        curr_t = t0 + timedelta(minutes=idx * 2)
        with Session(engine) as s:
            published_jobs: List[uuid.UUID] = []
            d_sum = dispatcher.dispatch_pending_jobs(
                s,
                publisher=lambda j, tid: (published_jobs.append(j.id) or tid),
                edition_id=ed_id,
                settings=cfg,
                now=curr_t,
            )
            assert d_sum.dispatched_jobs == 1
            out = processor.process_page(
                s,
                storage,
                failing_engine,
                page_id=page_id,
                job_id=published_jobs[0],
                settings=cfg,
                claim_now=curr_t,
            )
            assert out.outcome == expected_outcome
            assert out.attempt_count == idx
            s.commit()

    with Session(engine) as s:
        page_row = s.get(NewspaperPage, page_id)
        ed_row = s.get(NewspaperEdition, ed_id)
        assert page_row is not None and page_row.status == NewspaperPageStatus.FAILED.value
        assert page_row.attempt_count == 3
        assert ed_row is not None and ed_row.status == NewspaperEditionStatus.FAILED.value
        pending_jobs = s.execute(
            select(NewspaperJobOutbox).where(
                NewspaperJobOutbox.page_id == page_id,
                NewspaperJobOutbox.status == NewspaperOutboxStatus.PENDING.value,
            )
        ).scalars().all()
        assert pending_jobs == []

    # Verify autoflush=False (SyncSessionLocal production config) recovery on max-attempts expired lease
    NoAutoflushSession = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    with NoAutoflushSession() as s:
        _, pages2, _ = _seed_sqlite_edition(s, storage, page_count=1)
        p2_id = pages2[0].id
        p2_ed_id = pages2[0].edition_id
        p2 = s.get(NewspaperPage, p2_id)
        assert p2 is not None
        p2.status = NewspaperPageStatus.PROCESSING.value
        p2.attempt_count = 3
        p2.claim_token = uuid.uuid4()
        p2.lease_expires_at = t0
        s.commit()

    with NoAutoflushSession() as s:
        rec = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=60))
        assert rec.expired_leases_failed == 1
        s.commit()

    with NoAutoflushSession() as s:
        assert s.get(NewspaperPage, p2_id).status == NewspaperPageStatus.FAILED.value
        assert s.get(NewspaperEdition, p2_ed_id).status == NewspaperEditionStatus.FAILED.value


def test_l1_monotonic_dispatch_and_unlocked_refresh_never_regress_edition_status(tmp_path: Path) -> None:
    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "l1_monotonic")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    dispatcher = NewspaperOutboxDispatcher()
    t0 = datetime.now(timezone.utc) + timedelta(seconds=5)

    # 1. REGISTERED -> QUEUED promotes cleanly on dispatch
    with Session(engine) as s:
        ed_reg, _, _ = _seed_sqlite_edition(
            s, storage, page_count=1, edition_status=NewspaperEditionStatus.REGISTERED.value
        )
        ed_reg_id = ed_reg.id

    with Session(engine) as s:
        # Pre-load edition in identity map before dispatching to verify identity-map freshness
        pre_ed = s.get(NewspaperEdition, ed_reg_id)
        assert pre_ed is not None and pre_ed.status == NewspaperEditionStatus.REGISTERED.value
        d_sum = dispatcher.dispatch_pending_jobs(
            s, publisher=lambda _j, tid: tid, edition_id=ed_reg_id, settings=cfg, now=t0
        )
        assert d_sum.dispatched_jobs == 1
        s.commit()

    with Session(engine) as s:
        assert s.get(NewspaperEdition, ed_reg_id).status == NewspaperEditionStatus.QUEUED.value

    # 2. Terminal / active edition statuses (COMPLETED, PARTIAL_FAILURE, FAILED, PROCESSING) never regress!
    for preserved_status in (
        NewspaperEditionStatus.PROCESSING.value,
        NewspaperEditionStatus.COMPLETED.value,
        NewspaperEditionStatus.PARTIAL_FAILURE.value,
        NewspaperEditionStatus.FAILED.value,
    ):
        with Session(engine) as s:
            ed, pages, _ = _seed_sqlite_edition(
                s, storage, page_count=1, edition_status=preserved_status
            )
            ed_id = ed.id
            p_id = pages[0].id

        with Session(engine) as s:
            d_sum = dispatcher.dispatch_pending_jobs(
                s, publisher=lambda _j, tid: tid, edition_id=ed_id, settings=cfg, now=t0
            )
            assert d_sum.dispatched_jobs == 1
            assert s.get(NewspaperPage, p_id).status == NewspaperPageStatus.QUEUED.value
            assert s.get(NewspaperEdition, ed_id).status == preserved_status
            # Also verify refresh_edition_status(lock_edition=False) never regresses
            res_status = refresh_edition_status(s, ed_id, lock_edition=False)
            assert res_status == preserved_status
            s.commit()

        with Session(engine) as s:
            assert s.get(NewspaperEdition, ed_id).status == preserved_status


# ---------------------------------------------------------------------------
# LEVEL 2: Real PostgreSQL 16 Multi-Thread Concurrency & Failure Recovery
# ---------------------------------------------------------------------------


def test_pg16_concurrent_sibling_page_completion_reaches_completed(pg16_engine, tmp_path: Path) -> None:
    """Two real threads completing sibling pages simultaneously serialize via FOR UPDATE -> COMPLETED."""
    storage = LocalNewspaperStorage(tmp_path / "pg16_sibling_complete")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    outcome = _register_pg_edition(pg16_engine, storage, cfg, page_count=2)

    dispatcher = NewspaperOutboxDispatcher()
    published: List[Tuple[uuid.UUID, uuid.UUID]] = []
    t0 = datetime.now(timezone.utc)
    with Session(pg16_engine) as s:
        d_sum = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: (published.append((j.page_id, j.id)) or tid),
            edition_id=outcome.edition_id,
            settings=cfg,
            now=t0,
        )
        assert d_sum.dispatched_jobs == 2
        s.commit()

    barrier = threading.Barrier(2, timeout=15)
    errors: List[Exception] = []
    outcomes: List[str] = []
    out_lock = threading.Lock()

    class _BarrierMockEngine(BaseOCREngine):
        engine_name = "barrier_mock"
        engine_version = "v1"
        default_extraction_method = NewspaperExtractionMethod.MOCK

        def process_page(self, request: PageProcessingRequest) -> OCRPageResult:
            barrier.wait()
            return OCRPageResult(
                engine_name=self.engine_name,
                engine_version=self.engine_version,
                extraction_method=NewspaperExtractionMethod.MOCK,
                extracted_text=f"Page {request.page_number} concurrent OK",
                confidence=0.99,
            )

    def _run_worker(page_id: uuid.UUID, job_id: uuid.UUID, idx: int) -> None:
        try:
            proc = NewspaperPageProcessor()
            # Mirror production short-transaction flow in tasks.py:
            # Tx1 claims and commits BEFORE OCR runs; Tx2 persists and serializes refresh_edition_status.
            with Session(pg16_engine) as s_claim:
                req, tok, early = proc.claim_page(
                    s_claim,
                    page_id=page_id,
                    worker_id=f"thread-worker-{idx}",
                    job_id=job_id,
                    settings=cfg,
                    now=t0 + timedelta(seconds=1),
                )
                assert early is None and req is not None and tok is not None
                s_claim.commit()

            ocr_res = _BarrierMockEngine().process_page(req)
            with Session(pg16_engine) as s_save:
                res = proc.persist_success(
                    s_save,
                    page_id=page_id,
                    edition_id=outcome.edition_id,
                    claim_token=tok,
                    result=ocr_res,
                    job_id=job_id,
                    now=t0 + timedelta(seconds=2),
                )
                s_save.commit()
                with out_lock:
                    outcomes.append(res.outcome)
        except Exception as exc:
            with out_lock:
                errors.append(exc)

    t1 = threading.Thread(target=_run_worker, args=(published[0][0], published[0][1], 1))
    t2 = threading.Thread(target=_run_worker, args=(published[1][0], published[1][1], 2))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)

    assert not t1.is_alive() and not t2.is_alive()
    assert errors == []
    assert outcomes == ["completed", "completed"]

    with Session(pg16_engine) as s:
        ed = s.get(NewspaperEdition, outcome.edition_id)
        assert ed is not None and ed.status == NewspaperEditionStatus.COMPLETED.value


def test_pg16_concurrent_dispatch_vs_page_completion_no_regression_and_no_deadlock(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Concurrent outbox dispatcher + page completion never deadlocks and never regresses COMPLETED."""
    storage = LocalNewspaperStorage(tmp_path / "pg16_disp_race")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    outcome = _register_pg_edition(pg16_engine, storage, cfg, page_count=1)

    with Session(pg16_engine) as s:
        page = s.execute(
            select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)
        ).scalar_one()
        job = s.execute(
            select(NewspaperJobOutbox).where(NewspaperJobOutbox.edition_id == outcome.edition_id)
        ).scalar_one()
        page_id, job_id = page.id, job.id

    published_ev = threading.Event()
    worker_locked_page_ev = threading.Event()
    errors: List[Exception] = []
    err_lock = threading.Lock()
    t0 = datetime.now(timezone.utc)

    def _dispatcher_thread() -> None:
        try:
            disp = NewspaperOutboxDispatcher()

            def _slow_publish(_job: NewspaperJobOutbox, tid: str) -> str:
                # Simulate message pushed to broker BEFORE dispatcher DB commit; wait until worker
                # claims the page and reaches OCR/persist before dispatcher finishes its transaction.
                published_ev.set()
                assert worker_locked_page_ev.wait(timeout=15)
                threading.Event().wait(0.05)  # Give worker a moment to enter persist_success -> lock page
                return tid

            with Session(pg16_engine) as s_disp:
                disp.dispatch_pending_jobs(
                    s_disp,
                    publisher=_slow_publish,
                    edition_id=outcome.edition_id,
                    settings=cfg,
                    now=t0,
                )
                s_disp.commit()
        except Exception as exc:
            with err_lock:
                errors.append(exc)

    def _worker_thread() -> None:
        try:
            assert published_ev.wait(timeout=15)
            proc = NewspaperPageProcessor()
            # Step 1: Claim page before dispatcher commits
            with Session(pg16_engine) as s_claim:
                req, tok, early = proc.claim_page(
                    s_claim,
                    page_id=page_id,
                    worker_id="fast-worker",
                    job_id=job_id,
                    settings=cfg,
                    now=t0 + timedelta(seconds=1),
                )
                assert early is None and req is not None and tok is not None
                s_claim.commit()

            # Step 2: Signal dispatcher right before persist_success locks page & tries to update job
            worker_locked_page_ev.set()
            res = DeterministicMockOCREngine().process_page(req)
            with Session(pg16_engine) as s_save:
                out = proc.persist_success(
                    s_save,
                    page_id=page_id,
                    edition_id=outcome.edition_id,
                    claim_token=tok,
                    result=res,
                    job_id=job_id,
                    now=t0 + timedelta(seconds=2),
                )
                assert out.outcome == "completed"
                s_save.commit()
        except Exception as exc:
            with err_lock:
                errors.append(exc)

    td = threading.Thread(target=_dispatcher_thread)
    tw = threading.Thread(target=_worker_thread)
    td.start()
    tw.start()
    td.join(timeout=20)
    tw.join(timeout=20)

    assert not td.is_alive() and not tw.is_alive()
    assert errors == []

    with Session(pg16_engine) as s:
        p_row = s.get(NewspaperPage, page_id)
        ed_row = s.get(NewspaperEdition, outcome.edition_id)
        j_row = s.get(NewspaperJobOutbox, job_id)
        assert p_row is not None and p_row.status == NewspaperPageStatus.COMPLETED.value
        assert ed_row is not None and ed_row.status == NewspaperEditionStatus.COMPLETED.value
        assert j_row is not None and j_row.status == NewspaperOutboxStatus.PROCESSED.value


def test_pg16_duplicate_delivery_idempotency_and_concurrent_claim_no_double_attempt(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Simultaneous + sequential duplicate deliveries never double-increment attempt_count."""
    storage = LocalNewspaperStorage(tmp_path / "pg16_dup_delivery")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    outcome = _register_pg_edition(pg16_engine, storage, cfg, page_count=1)

    with Session(pg16_engine) as s:
        page = s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)).scalar_one()
        job = s.execute(select(NewspaperJobOutbox).where(NewspaperJobOutbox.edition_id == outcome.edition_id)).scalar_one()
        page_id, job_id = page.id, job.id

    t0 = datetime.now(timezone.utc)
    barrier = threading.Barrier(2, timeout=15)
    results: List[str] = []
    errors: List[Exception] = []
    lock = threading.Lock()

    def _compete_claim(worker_idx: int) -> None:
        try:
            proc = NewspaperPageProcessor()
            with Session(pg16_engine) as s:
                barrier.wait()
                res = proc.process_page(
                    s,
                    storage,
                    DeterministicMockOCREngine(),
                    page_id=page_id,
                    worker_id=f"dup-worker-{worker_idx}",
                    job_id=job_id,
                    settings=cfg,
                    claim_now=t0,
                )
                s.commit()
                with lock:
                    results.append(res.outcome)
        except Exception as exc:
            with lock:
                errors.append(exc)

    t1 = threading.Thread(target=_compete_claim, args=(1,))
    t2 = threading.Thread(target=_compete_claim, args=(2,))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)

    assert not t1.is_alive() and not t2.is_alive()
    assert errors == []
    assert sorted(results) == ["completed", "skipped"]

    # Sequential duplicate delivery after completion also skips idempotently
    with Session(pg16_engine) as s:
        proc = NewspaperPageProcessor()
        dup_out = proc.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=page_id,
            worker_id="dup-worker-late",
            job_id=job_id,
            settings=cfg,
            claim_now=t0 + timedelta(seconds=5),
        )
        assert dup_out.outcome == "skipped"
        assert dup_out.reason == "already_completed"
        assert s.get(NewspaperPage, page_id).attempt_count == 1
        s.commit()


def test_pg16_broker_publish_failure_backoff_and_render_reuse_across_ocr_retry(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Broker publish failure schedules backoff; OCR failure after render reuses verified PNG."""
    storage = LocalNewspaperStorage(tmp_path / "pg16_broker_render_reuse")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=10,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
    )
    outcome = _register_pg_edition(pg16_engine, storage, cfg, page_count=1)
    ed_id = outcome.edition_id
    t0 = datetime.now(timezone.utc)
    dispatcher = NewspaperOutboxDispatcher()
    processor = NewspaperPageProcessor()
    render_backend = _CountingStubRenderBackend()
    renderer = NewspaperPageRenderer(backend=render_backend, config=PDFRenderConfig.from_settings(cfg))

    # 1. Broker failure -> requeued with backoff (`available_at = t0 + 10s`)
    with Session(pg16_engine) as s:
        fail_sum = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda _j, _tid: (_ for _ in ()).throw(ConnectionError("Redis temporarily unavailable")),
            edition_id=ed_id,
            settings=cfg,
            now=t0,
        )
        assert fail_sum.requeued_with_backoff == 1
        s.commit()

    # Before backoff elapses -> 0 dispatched
    with Session(pg16_engine) as s:
        early_sum = dispatcher.dispatch_pending_jobs(
            s, publisher=lambda _j, tid: tid, edition_id=ed_id, settings=cfg, now=t0 + timedelta(seconds=5)
        )
        assert early_sum.dispatched_jobs == 0

    # After backoff -> dispatched cleanly
    dispatched_pairs: List[Tuple[uuid.UUID, uuid.UUID]] = []
    with Session(pg16_engine) as s:
        ok_sum = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: (dispatched_pairs.append((j.page_id, j.id)) or tid),
            edition_id=ed_id,
            settings=cfg,
            now=t0 + timedelta(seconds=12),
        )
        assert ok_sum.dispatched_jobs == 1
        s.commit()

    page_id, first_job_id = dispatched_pairs[0]
    ocr_engine = DeterministicMockOCREngine(
        attempt_behaviors={(1, 1): MockPageBehavior(action="retryable_error", error_code="SIM_GPU_TIMEOUT")}
    )

    # 2. Attempt 1: Renders PNG -> OCR fails transiently -> PNG preserved on page row
    with Session(pg16_engine) as s:
        res1 = processor.process_page(
            s,
            storage,
            ocr_engine,
            page_id=page_id,
            job_id=first_job_id,
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=13),
        )
        assert res1.outcome == "retry_scheduled"
        assert res1.next_outbox_job_id is not None
        assert render_backend.calls == [1]
        p_mid = s.get(NewspaperPage, page_id)
        assert p_mid is not None and p_mid.rendered_image_key is not None
        saved_png_key = p_mid.rendered_image_key
        saved_png_sha = p_mid.rendered_image_sha256
        assert storage.verify_integrity(saved_png_key, saved_png_sha)
        s.commit()

    # 3. Attempt 2 after retry backoff -> reuses verified PNG without re-rendering -> COMPLETED
    retry_pairs: List[Tuple[uuid.UUID, uuid.UUID]] = []
    with Session(pg16_engine) as s:
        d_retry = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: (retry_pairs.append((j.page_id, j.id)) or tid),
            edition_id=ed_id,
            settings=cfg,
            now=t0 + timedelta(seconds=30),
        )
        assert d_retry.dispatched_jobs == 1
        res2 = processor.process_page(
            s,
            storage,
            ocr_engine,
            page_id=page_id,
            job_id=retry_pairs[0][1],
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=31),
        )
        assert res2.outcome == "completed"
        assert res2.edition_status == NewspaperEditionStatus.COMPLETED.value
        assert render_backend.calls == [1]  # Strictly zero re-render!
        assert s.get(NewspaperPage, page_id).rendered_image_key == saved_png_key
        s.commit()


def test_pg16_expired_lease_recovery_stale_isolation_partial_failure_and_rerun(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Expired claim recovery + stale worker isolation -> PARTIAL_FAILURE -> rerun -> COMPLETED."""
    storage = LocalNewspaperStorage(tmp_path / "pg16_stale_recovery")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_LEASE_SECONDS=45,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
    )
    outcome = _register_pg_edition(pg16_engine, storage, cfg, page_count=2)
    ed_id = outcome.edition_id

    with Session(pg16_engine) as s:
        pages = {
            p.page_number: p.id
            for p in s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == ed_id)).scalars().all()
        }

    processor = NewspaperPageProcessor()
    dispatcher = NewspaperOutboxDispatcher()
    render_backend = _CountingStubRenderBackend()
    renderer = NewspaperPageRenderer(backend=render_backend, config=PDFRenderConfig.from_settings(cfg))
    t0 = datetime.now(timezone.utc)

    # 1. Worker 1 claims Page 1 with 30s lease and stalls before rendering
    with Session(pg16_engine) as s:
        req_stale, tok_stale, _ = processor.claim_page(
            s, page_id=pages[1], worker_id="stalled-worker-1", settings=cfg, lease_seconds=30, now=t0
        )
        assert req_stale is not None and tok_stale is not None
        s.commit()

    # 2. Lease expires -> recovery requeues Page 1 -> Worker 2 claims, renders, and completes Page 1
    with Session(pg16_engine) as s:
        rec = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=60))
        assert rec.expired_leases_requeued == 1
        dispatched: List[uuid.UUID] = []
        dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: (dispatched.append(j.id) or tid),
            edition_id=ed_id,
            settings=cfg,
            now=t0 + timedelta(seconds=61),
        )
        res_win = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=pages[1],
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=62),
        )
        assert res_win.outcome == "completed"
        p1_win = s.get(NewspaperPage, pages[1])
        assert p1_win is not None and p1_win.rendered_image_key is not None
        winner_key = p1_win.rendered_image_key
        winner_sha = p1_win.rendered_image_sha256
        winner_text = p1_win.ocr_text
        s.commit()

    # 3a. Stale worker late render CAS fails -> deletes orphan PNG, winner PNG untouched
    with Session(pg16_engine) as s:
        with pytest.raises(StaleRenderClaimError):
            renderer.ensure_page_rendered(
                storage,
                req_stale,
                on_rendered_asset=lambda asset: processor.persist_rendered_image(
                    s, page_id=pages[1], claim_token=tok_stale, asset=asset, now=t0 + timedelta(seconds=63)
                ),
            )
        s.commit()

    # 3b. Stale worker lease_renewer fails immediately with claim_lost -> StaleClaimError
    with Session(pg16_engine) as s:
        stale_renewer = processor.make_lease_renewer(
            s, page_id=pages[1], claim_token=tok_stale, lease_seconds=30
        )
        assert stale_renewer() is False
        assert stale_renewer.last_stop_reason == "claim_lost"

    # 3c. Stale worker late persist_success CAS fails -> winner OCR text & PNG untouched
    with Session(pg16_engine) as s:
        stale_out = processor.persist_success(
            s,
            page_id=pages[1],
            edition_id=ed_id,
            claim_token=tok_stale,
            result=OCRPageResult(
                engine_name="deterministic_mock_ocr",
                engine_version="stale-v1",
                extraction_method=NewspaperExtractionMethod.MOCK,
                extracted_text="STALE_OVERWRITE_REJECTED",
                confidence=0.1,
            ),
            now=t0 + timedelta(seconds=64),
        )
        assert stale_out.outcome == "stale_claim"
        p1_check = s.get(NewspaperPage, pages[1])
        assert p1_check is not None
        assert p1_check.ocr_text == winner_text
        assert p1_check.rendered_image_key == winner_key
        assert storage.verify_integrity(winner_key, winner_sha)
        pngs_on_disk = list((storage.root_dir / "pages").rglob("*.png"))
        assert len(pngs_on_disk) == 1
        s.commit()

    # 4. Page 2 hits permanent error -> PARTIAL_FAILURE; Page 1 stays COMPLETED
    with Session(pg16_engine) as s:
        p2_fail = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(
                page_behaviors={2: MockPageBehavior(action="non_retryable_error", error_code="CORRUPT_PAGE")}
            ),
            page_id=pages[2],
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=65),
        )
        assert p2_fail.outcome == "failed"
        assert p2_fail.edition_status == NewspaperEditionStatus.PARTIAL_FAILURE.value
        assert s.get(NewspaperPage, pages[1]).status == NewspaperPageStatus.COMPLETED.value

        # 5. Manual single-page rerun on Page 2 reuses PNG and completes edition -> COMPLETED
        renders_before = len(render_backend.calls)
        rerun_job = rerun_failed_page(s, pages[2], settings=cfg, now=t0 + timedelta(seconds=66))
        p2_done = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=pages[2],
            job_id=rerun_job.id,
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=67),
        )
        assert p2_done.outcome == "completed"
        assert p2_done.edition_status == NewspaperEditionStatus.COMPLETED.value
        assert len(render_backend.calls) == renders_before
        s.commit()


def test_gpu_capacity_keeps_long_batch_pending_until_worker_is_available(tmp_path: Path) -> None:
    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "gpu_backlog")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1,
        NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS=120,
        NEWSPAPER_OCR_LEASE_SECONDS=900,
    )
    dispatcher = NewspaperOutboxDispatcher()
    processor = NewspaperPageProcessor()
    start = datetime.now(timezone.utc) + timedelta(minutes=1)
    with Session(engine) as session:
        for _ in range(20):
            _seed_sqlite_edition(session, storage, page_count=3)
        _seed_sqlite_edition(session, storage, page_count=26)
        jobs = session.scalars(select(NewspaperJobOutbox).order_by(NewspaperJobOutbox.created_at)).all()
        job_ids = [job.id for job in jobs]
        for job in jobs:
            job.available_at = start
        session.commit()
        assert dispatcher.dispatch_pending_jobs(
            session, publisher=lambda *_: pytest.fail("Scheduled job published early"),
            settings=cfg, now=start - timedelta(seconds=1),
        ).dispatched_jobs == 0
        for index in range(len(job_ids)):
            now = start + timedelta(minutes=index * 5)
            published = []
            assert dispatcher.dispatch_pending_jobs(
                session, publisher=lambda job, tid: (published.append(job.id) or tid),
                settings=cfg, now=now,
            ).dispatched_jobs == 1
            job = session.get(NewspaperJobOutbox, published[0])
            request, token, early = processor.claim_page(
                session, page_id=job.page_id, job_id=job.id, worker_id="gpu-test", settings=cfg, now=now,
            )
            assert request is not None and token is not None and early is None
            session.commit()
            later = now + timedelta(minutes=4)
            assert dispatcher.dispatch_pending_jobs(
                session, publisher=lambda *_: pytest.fail("GPU capacity exceeded"), settings=cfg, now=later,
            ).dispatched_jobs == 0
            recovery = recover_expired_leases_and_dispatches(session, settings=cfg, now=later)
            assert recovery.stale_dispatches_failed == 0
            assert recovery.stale_dispatches_requeued == 0
            # Simulate the completion transaction without GPU inference.
            page = session.get(NewspaperPage, job.page_id)
            page.status = NewspaperPageStatus.COMPLETED.value
            job.status = NewspaperOutboxStatus.PROCESSED.value
            session.commit()
        assert all(session.get(NewspaperJobOutbox, job_id).attempts == 1 for job_id in job_ids)


def test_registration_persists_scheduled_dispatch_time(tmp_path: Path) -> None:
    from eureka.newspaper.repositories import persist_edition_bundle_with_assets

    engine = _new_sqlite_engine()
    storage = LocalNewspaperStorage(tmp_path / "scheduled_upload")
    scheduled = datetime.now(timezone.utc) + timedelta(hours=2)
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
                   NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1)
    with Session(engine) as session:
        _, _, jobs = persist_edition_bundle_with_assets(
            session, storage, publication_code="lokmat", publication_name="Lokmat",
            edition_code="pune", publish_date=date(2026, 12, 23), source_type="direct_upload",
            original_payload=_make_synthetic_pdf(2), expected_page_count=2, process_after=scheduled,
        )
        assert len(jobs) == 2
        session.commit()
        dispatcher = NewspaperOutboxDispatcher()
        assert dispatcher.dispatch_pending_jobs(
            session, settings=cfg, publisher=lambda *_: pytest.fail("Published before scheduled time"),
            now=scheduled - timedelta(seconds=1),
        ).dispatched_jobs == 0
        assert dispatcher.dispatch_pending_jobs(
            session, settings=cfg, publisher=lambda _, task_id: task_id, now=scheduled,
        ).dispatched_jobs == 1
