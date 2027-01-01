"""Phase 4D Integrated Verification Suite (Levels 1-4): Rendering, Provisional PaddleOCR GPU, SFTP & Pipeline.

Covers:
- Level 1: Task/engine resolution (`mock`, `paddleocr_gpu`, fail-closed `document_ai`),
           disabled-by-default SFTP polling task, lazy-import isolation, zero public routes,
           worker dependency manifest isolation, and docker-compose validation.
- Level 2 & Level 3 (Disposable PG16 port 5433 + optional isolated Redis port 6379):
           * SFTP simulator poll -> EditionBundle registration -> deduplication on repeat poll
           * Independent page rendering + CAS persistence before native text / OCR
           * Native PDF extraction remains available even when a rendered image already exists
           * Rendered page image survives OCR failure and is reused without re-rendering on retry
           * Stale worker losing claim during rendering deletes orphan PNG and never overwrites winner
           * Provisional PaddleOCRGPUEngine (mocked pipeline) persists NFC text, <=128-char model version,
             provenance, and private extraction evidence JSON cleanly
           * Sibling page failure isolation (`PARTIAL_FAILURE`) -> manual rerun without re-rendering
           * Zero writes to Neo4j `outbox_events` and unchanged general Celery queue routing
           * Live Redis `newspaper_ocr` queue dispatch check when `EUREKA_TEST_REDIS_URL` is set
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.models.orm import OutboxEvent
from eureka.newspaper import (
    DeterministicMockOCREngine,
    DirectUploadAdapter,
    LocalNewspaperStorage,
    LocalSFTPSimulatorTransport,
    NativePDFPageText,
    NativePDFTextExtractor,
    NewspaperAcquisitionService,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperJobOutbox,
    NewspaperOutboxDispatcher,
    NewspaperPage,
    NewspaperPageProcessor,
    NewspaperPageRenderer,
    NewspaperPageStatus,
    NonRetryableOCRError,
    PDFRenderConfig,
    PaddleOCRGPUConfig,
    PaddleOCRGPUEngine,
    PaddleRuntimeInfo,
    RenderedBitmap,
    RetryableOCRError,
    SFTPConnectionConfig,
    StaleRenderClaimError,
    compute_sha256_bytes,
    format_openssh_known_hosts_line,
    recover_expired_leases_and_dispatches,
    rerun_failed_page,
)
from eureka.newspaper.tasks import (
    _resolve_ocr_engine,
    _resolve_page_renderer,
    dispatch_newspaper_outbox_task,
    poll_newspaper_sftp_task,
    process_newspaper_page_task,
)

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")
RAW_REDIS_URL = os.getenv("EUREKA_TEST_REDIS_URL")

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xff\xff?"
    b"\x00\x05\xfe\x02\xfeA\x89\x18\xab\x00\x00\x00\x00IEND\xaeB`\x82"
)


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
    """Deterministic stub PDFRenderBackend counting render calls and tracking page numbers."""

    renderer_name = "stub_pdf_render"

    def __init__(self, *, width_px: int = 800, height_px: int = 1200) -> None:
        self.width_px = width_px
        self.height_px = height_px
        self.calls: List[int] = []

    def render_page(self, pdf_bytes: bytes, page_number: int, config: PDFRenderConfig) -> RenderedBitmap:
        self.calls.append(page_number)
        # Distinct deterministic valid PNG-like bytes per page (IHDR header matches PNG_1X1 + page tag)
        payload = PNG_1X1 + f"page-{page_number}-call-{len(self.calls)}".encode("ascii")
        return RenderedBitmap(
            png_bytes=payload,
            width_px=self.width_px,
            height_px=self.height_px,
            page_number=page_number,
            page_count=2,
            effective_dpi=float(config.dpi),
            downscaled=False,
            renderer_name=self.renderer_name,
            renderer_version="stub-render-1.0",
        )


class _StubPDFTextBackend:
    extractor_name = "stub_pdf_text"

    def __init__(self, page_texts: Dict[int, Tuple[str, float, float]]) -> None:
        self.page_texts = page_texts
        self.calls: List[int] = []

    def extract_page_text(self, pdf_bytes: bytes, page_number: int) -> NativePDFPageText:
        self.calls.append(page_number)
        raw, w, h = self.page_texts[page_number]
        return NativePDFPageText(
            page_number=page_number,
            page_count=len(self.page_texts),
            raw_text=raw,
            normalized_text=raw,
            page_width_pt=w,
            page_height_pt=h,
            extractor_name=self.extractor_name,
            extractor_version="stub-1.0",
        )


class _FakeImage:
    def __init__(self, width: int = 800, height: int = 1200) -> None:
        self.size = (width, height)

    def crop(self, box: Tuple[int, int, int, int]) -> "_FakeImage":
        return _FakeImage(box[2] - box[0], box[3] - box[1])

    def __array__(self, dtype: Any = None) -> np.ndarray:
        return np.zeros((self.size[1], self.size[0], 3), dtype=dtype or np.uint8)


class _FakePaddlePipeline:
    """Mocked PaddleOCR 3.x pipeline supporting transient failures and max_candidates readback."""

    def __init__(self, outcomes: List[Any]) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0
        self.paddlex_pipeline = SimpleNamespace(
            text_det_model=SimpleNamespace(
                model_name="PP-OCRv5_mobile_det",
                post_op=SimpleNamespace(max_candidates=1000),
            ),
            text_rec_model=SimpleNamespace(model_name="devanagari_PP-OCRv5_mobile_rec"),
        )

    def predict(self, _img_arr: Any) -> List[Dict[str, Any]]:
        self.calls += 1
        nxt = self.outcomes.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def pg16_engine():
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 Phase 4D integration tests.")
    valid_url = validate_strict_migration_target(RAW_TEST_URL)
    engine = create_engine(valid_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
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
        engine.dispose()


# ---------------------------------------------------------------------------
# LEVEL 1: Integration Wiring, Flags, Lazy Isolation & Manifest Checks
# ---------------------------------------------------------------------------


def test_l1_phase4d_engine_resolver_sftp_task_flags_and_isolation() -> None:
    defaults = Settings()
    assert defaults.NEWSPAPER_PIPELINE_ENABLED is False
    assert defaults.NEWSPAPER_OCR_ENGINE == "mock"
    assert defaults.NEWSPAPER_OCR_EXTERNAL_ENABLED is False
    assert defaults.NEWSPAPER_SFTP_ENABLED is False
    assert defaults.NEWSPAPER_PDF_RENDER_ENABLED is True
    assert defaults.NEWSPAPER_PADDLE_MAX_CANDIDATES == 10000

    # Engine resolver supports mock, paddleocr_gpu, and fail-closed document_ai
    assert isinstance(_resolve_ocr_engine(defaults), DeterministicMockOCREngine)
    paddle_eng = _resolve_ocr_engine(Settings(NEWSPAPER_OCR_ENGINE="paddleocr_gpu"))
    assert isinstance(paddle_eng, PaddleOCRGPUEngine)
    assert paddle_eng.config.max_candidates == 10000
    assert paddle_eng.config.lang == "mr"
    assert paddle_eng.config.device == "gpu:0"

    with pytest.raises(NonRetryableOCRError) as docai_exc:
        _resolve_ocr_engine(Settings(NEWSPAPER_OCR_ENGINE="document_ai", NEWSPAPER_OCR_EXTERNAL_ENABLED=False))
    assert docai_exc.value.error_code == "EXTERNAL_OCR_DISABLED"

    # SFTP task stays disabled by default and never connects when pipeline or SFTP is disabled
    sftp_disabled_1 = poll_newspaper_sftp_task.run(settings=Settings(NEWSPAPER_PIPELINE_ENABLED=False))
    assert sftp_disabled_1["status"] == "disabled"
    sftp_disabled_2 = poll_newspaper_sftp_task.run(
        settings=Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_SFTP_ENABLED=False)
    )
    assert sftp_disabled_2["status"] == "disabled"
    assert sftp_disabled_2["reason"] == "NEWSPAPER_SFTP_ENABLED=false"

    # Automatic SFTP polling must NOT be registered in Beat schedule; newspaper_ocr route stays isolated
    beat = celery_app.conf.beat_schedule or {}
    assert not any("sftp" in key.lower() or "sftp" in str(val.get("task", "")).lower() for key, val in beat.items())
    routes = celery_app.conf.task_routes or {}
    assert routes["eureka.newspaper.tasks.*"]["queue"] == "newspaper_ocr"
    for pattern, route_cfg in routes.items():
        if not pattern.startswith("eureka.newspaper."):
            assert route_cfg.get("queue") != "newspaper_ocr"

    # Zero heavy ML/PDF/SFTP libraries imported in clean API/task process; zero /newspaper HTTP routes exposed
    # Other test modules may legitimately import worker dependencies during collection.
    subprocess.run(
        [sys.executable, "-c", "import sys; from eureka.newspaper import tasks; "
         "from eureka.api.main import app; "
         "assert not any(mod in sys.modules for mod in ('fitz','pymupdf','paddle','paddleocr','paddlex','pypdfium2','paramiko')); "
         "assert not any('newspaper' in getattr(r,'path','').lower() for r in app.routes)"],
        env=dict(os.environ, NEWSPAPER_PIPELINE_ENABLED="false"), check=True, timeout=60,
    )

    # Dependency manifest separation preserved
    backend_dir = Path(__file__).resolve().parent.parent
    main_reqs = (backend_dir / "requirements.txt").read_text(encoding="utf-8").lower()
    for pkg in ("pymupdf", "pypdfium2", "paddleocr", "paddlepaddle", "paramiko", "google-cloud-documentai"):
        assert pkg not in main_reqs
    worker_reqs = (backend_dir / "requirements-newspaper-worker.txt").read_text(encoding="utf-8").lower()
    for pkg in ("pypdfium2", "pillow", "google-cloud-documentai", "paramiko"):
        assert pkg in worker_reqs
    gpu_reqs = (backend_dir / "requirements-newspaper-gpu-worker.txt").read_text(encoding="utf-8").lower()
    for pkg in ("paddleocr==3.4.1", "paddlex==3.4.3", "paddlepaddle-gpu==3.3.1"):
        assert pkg in gpu_reqs


def test_l1_docker_compose_validates_cleanly_after_phase4d() -> None:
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
        pytest.skip("docker CLI not available")
    assert proc.returncode == 0, f"docker compose config failed: {proc.stderr}"


# ---------------------------------------------------------------------------
# LEVEL 2 & LEVEL 3: End-to-End Vertical Slice on Disposable PG16 (5433)
# ---------------------------------------------------------------------------


def test_l2_l3_sftp_render_native_pdf_and_paddle_retry_vertical_slice(
    pg16_engine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Vertical slice: SFTP poll -> dedup -> render -> native PDF OR PaddleOCR GPU retry -> image reused -> COMPLETED."""
    storage = LocalNewspaperStorage(tmp_path / "private_store")
    sftp_root = tmp_path / "sftp_remote"
    outbound_dir = sftp_root / "outbound"
    outbound_dir.mkdir(parents=True)

    host_key_bytes = b"eureka-phase4d-sim-host-key-v1"
    known_hosts_file = tmp_path / "known_hosts"
    known_hosts_file.write_text(
        format_openssh_known_hosts_line("sftp.dgipr.sim", 2222, host_key_bytes) + "\n",
        encoding="utf-8",
    )
    priv_key_file = tmp_path / "id_ed25519"
    priv_key_file.write_text("SIMULATED_PRIVATE_KEY", encoding="utf-8")

    pdf_bytes = _make_synthetic_pdf(page_count=2)
    pub_code = f"loksatta_p4d_{uuid.uuid4().hex[:8]}"
    pdf_name = f"{pub_code}__mumbai-main__2026-12-16.pdf"
    pdf_file = outbound_dir / pdf_name
    pdf_file.write_bytes(pdf_bytes)
    (outbound_dir / f"{pdf_name}.manifest.json").write_text(
        json.dumps(
            {
                "publication_code": pub_code,
                "publication_name": f"Loksatta P4D {pub_code}",
                "edition_code": "mumbai-main",
                "publish_date": "2026-12-16",
                "sha256": compute_sha256_bytes(pdf_bytes),
                "metadata": {"feed": "sim_dgipr"},
            }
        ),
        encoding="utf-8",
    )
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).timestamp()
    os.utime(pdf_file, (old_ts, old_ts))

    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_SFTP_ENABLED=True,
        NEWSPAPER_SFTP_HOST="sftp.dgipr.sim",
        NEWSPAPER_SFTP_PORT=2222,
        NEWSPAPER_SFTP_USERNAME="dgipr_pull",
        NEWSPAPER_SFTP_KNOWN_HOSTS_PATH=str(known_hosts_file),
        NEWSPAPER_SFTP_PRIVATE_KEY_PATH=str(priv_key_file),
        NEWSPAPER_SFTP_REMOTE_DIR="/outbound",
        NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS=5.0,
        NEWSPAPER_OCR_ENGINE="paddleocr_gpu",
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=1,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
    )
    sftp_cfg = SFTPConnectionConfig.from_settings(cfg, stability_recheck_delay_seconds=0.0)
    sim_transport = LocalSFTPSimulatorTransport(
        sftp_root,
        sftp_cfg,
        server_host_key_bytes=host_key_bytes,
    )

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
        neo4j_before = s.execute(select(func.count(OutboxEvent.id))).scalar_one()

    # 1. Poll SFTP simulator via Celery task entrypoint -> registers 1 edition & 2 outbox jobs
    poll_1 = poll_newspaper_sftp_task.run(
        session_factory=_pg_ctx,
        storage=storage,
        sftp_config=sftp_cfg,
        transport=sim_transport,
        settings=cfg,
    )
    assert poll_1["status"] == "ok"
    assert poll_1["acquired"] == 1
    assert poll_1["deduplicated"] == 0
    assert poll_1["failed"] == 0

    # 2. Repeat SFTP poll -> deduplicates cleanly without creating extra editions/jobs
    poll_2 = poll_newspaper_sftp_task.run(
        session_factory=_pg_ctx,
        storage=storage,
        sftp_config=sftp_cfg,
        transport=sim_transport,
        settings=cfg,
    )
    assert poll_2["status"] == "ok"
    assert poll_2["acquired"] == 0
    assert poll_2["deduplicated"] == 1

    with Session(pg16_engine) as s:
        edition = s.execute(
            select(NewspaperEdition)
            .where(NewspaperEdition.original_sha256 == compute_sha256_bytes(pdf_bytes))
            .order_by(NewspaperEdition.created_at.desc())
        ).scalars().first()
        assert edition is not None
        assert edition.source_type == "sftp_pull"
        assert edition.source_reference == f"sftp://sftp.dgipr.sim:2222/outbound/{pdf_name}"
        edition_id = edition.id
        pages = {
            p.page_number: p.id
            for p in s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == edition_id)).scalars().all()
        }
        jobs = {
            j.page_id: j.id
            for j in s.execute(select(NewspaperJobOutbox).where(NewspaperJobOutbox.edition_id == edition_id)).scalars().all()
        }

    # 3. Prepare renderer + native PDF extractor + mocked PaddleOCR GPU engine
    render_backend = _CountingStubRenderBackend(width_px=800, height_px=1200)
    renderer = NewspaperPageRenderer(backend=render_backend, config=PDFRenderConfig.from_settings(cfg))

    clean_marathi = (
        "महाराष्ट्र शासनाच्या माहिती व जनसंपर्क महासंचालनालयामार्फत राज्यातील सर्व जिल्हा कार्यालयांचा "
        "दैनिक विकास आढावा प्रसिद्ध करण्यात आला. नागरिकांसाठी डिजिटल सेवा अधिक सक्षम केली आहे. "
    ) * 5
    visual_corrupt_text = (
        "नागपुर, शुक्रवार, 4 िदसंबर 2026 पिरसीमन िवशेष िरिजजुकी िसब्बल पर िटप्पणी " * 6
    )
    pdf_backend = _StubPDFTextBackend(
        {
            1: (clean_marathi, 985.0, 1559.0),
            2: (visual_corrupt_text, 985.0, 1559.0),
        }
    )
    pdf_extractor = NativePDFTextExtractor(backend=pdf_backend)

    fake_pipeline = _FakePaddlePipeline(
        outcomes=[
            RuntimeError("CUDA out of memory while decoding tile"),  # Page 2 attempt 1 -> RetryableOCRError
            [
                {
                    "res": {
                        "rec_texts": ["\u0958 बातमी मजकूर"],
                        "rec_scores": [0.96],
                        "rec_boxes": [[40, 50, 420, 95]],
                    }
                }
            ],
        ]
    )
    paddle_engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig.from_settings(cfg),
        storage=storage,
        runtime_probe=lambda _c: PaddleRuntimeInfo(
            paddle_version="3.3.1",
            paddleocr_version="3.4.1",
            paddlex_version="3.4.3",
            compiled_with_cuda=True,
            gpu_count=1,
            active_device="gpu:0",
        ),
        pipeline_factory=lambda _c: fake_pipeline,
        image_decoder=lambda _b: _FakeImage(800, 1200),
        settings=cfg,
    )

    # 4. Page 1: Renders PNG -> persists rendered_image_key via CAS -> Native PDF text STILL runs & wins!
    res_p1 = process_newspaper_page_task.run(
        str(pages[1]),
        job_id=str(jobs[pages[1]]),
        session_factory=_pg_ctx,
        storage=storage,
        engine=paddle_engine,
        pdf_extractor=pdf_extractor,
        renderer=renderer,
        settings=cfg,
    )
    assert res_p1["status"] == "completed"
    assert render_backend.calls == [1]
    assert pdf_backend.calls == [1]
    assert fake_pipeline.calls == 0

    with Session(pg16_engine) as s:
        p1 = s.get(NewspaperPage, pages[1])
        assert p1 is not None
        assert p1.extraction_method == NewspaperExtractionMethod.PDF_TEXT.value
        assert p1.rendered_image_key is not None
        assert p1.rendered_image_sha256 is not None
        assert storage.verify_integrity(p1.rendered_image_key, p1.rendered_image_sha256)

    # 5. Page 2 attempt 1: Renders PNG & persists CAS -> Native PDF rejected -> PaddleOCR transient CUDA OOM -> RETRY_ELIGIBLE
    res_p2_fail = process_newspaper_page_task.run(
        str(pages[2]),
        job_id=str(jobs[pages[2]]),
        session_factory=_pg_ctx,
        storage=storage,
        engine=paddle_engine,
        pdf_extractor=pdf_extractor,
        renderer=renderer,
        settings=cfg,
    )
    assert res_p2_fail["status"] == "retry_scheduled"
    assert render_backend.calls == [1, 2]

    with Session(pg16_engine) as s:
        p2_after_fail = s.get(NewspaperPage, pages[2])
        assert p2_after_fail is not None
        assert p2_after_fail.status == NewspaperPageStatus.RETRY_ELIGIBLE.value
        assert p2_after_fail.rendered_image_key is not None
        assert p2_after_fail.rendered_image_sha256 is not None
        saved_p2_key = p2_after_fail.rendered_image_key
        saved_p2_sha = p2_after_fail.rendered_image_sha256
        assert storage.verify_integrity(saved_p2_key, saved_p2_sha)
        retry_job = (
            s.execute(
                select(NewspaperJobOutbox)
                .where(NewspaperJobOutbox.page_id == pages[2], NewspaperJobOutbox.job_type == "PAGE_OCR_RETRY")
                .order_by(NewspaperJobOutbox.created_at.desc())
            )
            .scalars()
            .first()
        )
        assert retry_job is not None
        retry_job_id = str(retry_job.id)

    # 6. Page 2 attempt 2: REUSES rendered PNG (no extra render!), Native PDF check still runs, PaddleOCR succeeds!
    res_p2_ok = process_newspaper_page_task.run(
        str(pages[2]),
        job_id=retry_job_id,
        session_factory=_pg_ctx,
        storage=storage,
        engine=paddle_engine,
        pdf_extractor=pdf_extractor,
        renderer=renderer,
        settings=cfg,
    )
    assert res_p2_ok["status"] == "completed"
    assert res_p2_ok["edition_status"] == NewspaperEditionStatus.COMPLETED.value
    assert render_backend.calls == [1, 2]  # Page 2 was NOT re-rendered on retry!
    assert pdf_backend.calls == [1, 2, 2]  # Native PDF extraction remained available even with rendered image!
    assert fake_pipeline.calls == 2

    with Session(pg16_engine) as s:
        p2_done = s.get(NewspaperPage, pages[2])
        assert p2_done is not None
        assert p2_done.rendered_image_key == saved_p2_key
        assert p2_done.rendered_image_sha256 == saved_p2_sha
        assert p2_done.extraction_method == NewspaperExtractionMethod.OCR.value
        assert p2_done.ocr_engine == "paddleocr_gpu"
        assert p2_done.ocr_model_version is not None and len(p2_done.ocr_model_version) <= 128
        assert p2_done.ocr_text == "\u0915\u093c बातमी मजकूर"  # NFC normalized
        assert p2_done.confidence == 0.96

        # Private extraction evidence JSON written atomically under storage.root_dir / evidence
        evidence_files = list((storage.root_dir / "evidence").rglob("*.json"))
        assert len(evidence_files) == 1
        ev_data = json.loads(evidence_files[0].read_text(encoding="utf-8"))
        assert ev_data["effective_max_candidates"] == 10000
        assert ev_data["lang"] == "mr"
        assert ev_data["raw_regions"][0]["text"] == "\u0915\u093c बातमी मजकूर"

        neo4j_after = s.execute(select(func.count(OutboxEvent.id))).scalar_one()
        assert neo4j_after == neo4j_before


def test_l2_stale_render_claim_cleanup_partial_failure_and_rerun_without_rerender(
    pg16_engine,
    tmp_path: Path,
) -> None:
    """Verify stale worker cannot overwrite newer worker's rendered asset and rerun reuses valid PNG."""
    storage = LocalNewspaperStorage(tmp_path / "stale_render_store")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_LEASE_SECONDS=45,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
    )
    pdf_bytes = _make_synthetic_pdf(page_count=2)
    pub_code = f"sakal_p4d_{uuid.uuid4().hex[:8]}"
    bundle = DirectUploadAdapter().acquire(
        publication_code=pub_code,
        publication_name=f"Sakal {pub_code}",
        edition_code="pune-stale",
        publish_date=date(2026, 12, 16),
        filename=f"{pub_code}.pdf",
        payload=pdf_bytes,
    )
    with Session(pg16_engine) as s:
        outcome = NewspaperAcquisitionService(settings=cfg).register_bundle(s, storage, bundle)
        s.commit()
        pages = {
            p.page_number: p.id
            for p in s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)).scalars().all()
        }

    processor = NewspaperPageProcessor()
    render_backend = _CountingStubRenderBackend()
    renderer = NewspaperPageRenderer(backend=render_backend, config=PDFRenderConfig.from_settings(cfg))
    t0 = datetime.now(timezone.utc)

    # 1. Worker 1 claims Page 1 at t0 with 30s lease and stalls before rendering
    with Session(pg16_engine) as s:
        req_stale, tok_stale, _ = processor.claim_page(
            s, page_id=pages[1], worker_id="stale-worker", settings=cfg, lease_seconds=30, now=t0
        )
        assert req_stale is not None and tok_stale is not None
        s.commit()

    # 2. Lease expires at t0+60s -> recovery re-arms Page 1 -> Worker 2 claims, renders, and completes Page 1
    with Session(pg16_engine) as s:
        rec = recover_expired_leases_and_dispatches(s, settings=cfg, now=t0 + timedelta(seconds=60))
        assert rec.expired_leases_requeued == 1
        res_winner = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=pages[1],
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=61),
        )
        assert res_winner.outcome == "completed"
        winner_row = s.get(NewspaperPage, pages[1])
        assert winner_row is not None and winner_row.rendered_image_key is not None
        winner_key = winner_row.rendered_image_key
        winner_sha = winner_row.rendered_image_sha256
        s.commit()

    # 3. Stale Worker 1 wakes up and tries ensure_page_rendered -> CAS fails -> orphan deleted, winner untouched!
    with Session(pg16_engine) as s:
        with pytest.raises(StaleRenderClaimError):
            renderer.ensure_page_rendered(
                storage,
                req_stale,
                on_rendered_asset=lambda asset: processor.persist_rendered_image(
                    s, page_id=pages[1], claim_token=tok_stale, asset=asset, now=t0 + timedelta(seconds=62)
                ),
            )
        s.commit()

    all_page_files = sorted(p for p in (storage.root_dir / "pages").rglob("*.png") if p.is_file())
    assert len(all_page_files) == 1
    assert storage.resolve_path(winner_key) == all_page_files[0]
    assert storage.verify_integrity(winner_key, winner_sha)

    # 4. Page 2 renders PNG, then hits NonRetryableOCRError -> PARTIAL_FAILURE, yet Page 2 PNG survives!
    from eureka.newspaper import MockPageBehavior

    failing_engine = DeterministicMockOCREngine(
        page_behaviors={2: MockPageBehavior(action="non_retryable_error", error_code="PERMANENT_BAD_SCAN")}
    )
    with Session(pg16_engine) as s:
        p2_fail = processor.process_page(
            s,
            storage,
            failing_engine,
            page_id=pages[2],
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=63),
        )
        assert p2_fail.outcome == "failed"
        assert p2_fail.edition_status == NewspaperEditionStatus.PARTIAL_FAILURE.value
        p2_row = s.get(NewspaperPage, pages[2])
        assert p2_row is not None and p2_row.rendered_image_key is not None
        p2_img_key = p2_row.rendered_image_key
        p2_img_sha = p2_row.rendered_image_sha256
        assert storage.verify_integrity(p2_img_key, p2_img_sha)

        # 5. Manual rerun of Page 2 reuses existing PNG without re-rendering -> Edition COMPLETED!
        render_calls_before_rerun = len(render_backend.calls)
        rerun_job = rerun_failed_page(s, pages[2], settings=cfg, now=t0 + timedelta(seconds=65))
        p2_fixed = processor.process_page(
            s,
            storage,
            DeterministicMockOCREngine(),
            page_id=pages[2],
            job_id=rerun_job.id,
            settings=cfg,
            renderer=renderer,
            claim_now=t0 + timedelta(seconds=66),
        )
        assert p2_fixed.outcome == "completed"
        assert p2_fixed.edition_status == NewspaperEditionStatus.COMPLETED.value
        assert len(render_backend.calls) == render_calls_before_rerun
        assert s.get(NewspaperPage, pages[2]).rendered_image_key == p2_img_key
        s.commit()


def test_l3_live_redis_outbox_dispatch_to_isolated_newspaper_ocr_queue(pg16_engine, tmp_path: Path) -> None:
    """Verify real Redis broker dispatch pushes only to `newspaper_ocr` without polluting general queues."""
    if not RAW_REDIS_URL:
        pytest.skip("EUREKA_TEST_REDIS_URL not set; skipping live Redis broker dispatch check.")

    import redis

    r_client = redis.Redis.from_url(RAW_REDIS_URL, decode_responses=True)
    try:
        r_client.ping()
    except Exception as exc:
        pytest.skip(f"Redis unreachable at {RAW_REDIS_URL}: {exc}")

    # Flush isolated test Redis queue keys before checking
    for q_name in ("newspaper_ocr", "default", "quad_ingestion", "irf_binding", "processor", "outbox"):
        r_client.delete(q_name)

    storage = LocalNewspaperStorage(tmp_path / "redis_dispatch_store")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        CELERY_BROKER_URL=RAW_REDIS_URL,
    )
    pdf_bytes = _make_synthetic_pdf(page_count=1)
    bundle = DirectUploadAdapter().acquire(
        publication_code=f"lokmat_redis_{uuid.uuid4().hex[:8]}",
        publication_name="Lokmat Redis Dispatch",
        edition_code="mumbai-redis",
        publish_date=date(2026, 12, 16),
        filename="lokmat_redis.pdf",
        payload=pdf_bytes,
    )
    with Session(pg16_engine) as s:
        outcome = NewspaperAcquisitionService(settings=cfg).register_bundle(s, storage, bundle)
        s.commit()
        edition_id = outcome.edition_id

    # Temporarily point celery_app broker to isolated test Redis and ensure async queuing (not eager)
    prev_broker = celery_app.conf.broker_url
    prev_eager = celery_app.conf.task_always_eager
    celery_app.conf.broker_url = RAW_REDIS_URL
    celery_app.conf.task_always_eager = False
    try:
        dispatcher = NewspaperOutboxDispatcher()
        with Session(pg16_engine) as s:
            summary = dispatcher.dispatch_pending_jobs(
                s,
                publisher=lambda job, tid: str(
                    process_newspaper_page_task.apply_async(
                        kwargs={"page_id": str(job.page_id), "job_id": str(job.id)},
                        task_id=tid,
                        queue="newspaper_ocr",
                        ignore_result=True,
                    ).id
                ),
                edition_id=edition_id,
                settings=cfg,
            )
            s.commit()
        assert summary.dispatched_jobs == 1
        assert r_client.llen("newspaper_ocr") == 1
        for general_q in ("default", "quad_ingestion", "irf_binding", "processor", "outbox"):
            assert r_client.llen(general_q) == 0
    finally:
        r_client.delete("newspaper_ocr")
        celery_app.conf.broker_url = prev_broker
        celery_app.conf.task_always_eager = prev_eager
