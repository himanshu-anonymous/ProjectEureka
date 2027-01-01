"""Phase 4B verification suite (L1 Unit, L2 PG16 Integration, L4 E2E PDF->Gate->OCR Fallback).

Note: Live GCP Document AI cloud calls are NOT executed unless authorized credentials and
`NEWSPAPER_OCR_EXTERNAL_ENABLED=true` are configured externally; tests here verify adapter
behavior, error classification, and serialization deterministically with mocked clients.
"""

from __future__ import annotations

import os
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.newspaper import (
    DeterministicMockOCREngine,
    DirectUploadAdapter,
    DocumentAIConfig,
    DocumentAIOCREngine,
    LocalNewspaperStorage,
    MOCK_TEXT_BANNER,
    MockPageBehavior,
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
    NewspaperPageStatus,
    NonRetryableOCRError,
    PDFTextUsabilityConfig,
    PageProcessingRequest,
    PyPDFium2TextBackend,
    RetryableOCRError,
    TextUsabilityReasonCode,
    evaluate_native_text_usability,
    extract_ordered_text_and_confidence,
    map_document_ai_error,
)

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")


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


class _StubPDFTextBackend:
    """In-memory PDF text backend simulating extracted per-page PDF text without native C binaries."""

    extractor_name = "stub_pdf_text"

    def __init__(self, page_texts: Dict[int, Tuple[str, float, float]]) -> None:
        self.page_texts = page_texts

    def extract_page_text(self, pdf_bytes: bytes, page_number: int) -> NativePDFPageText:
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


class _MockDocAIClient:
    """Mocked DocumentProcessorServiceClient tracking calls and simulating regional responses/errors."""

    def __init__(self, outcomes: List[Any], *, proc_state: str = "DEPLOYED") -> None:
        self.outcomes = list(outcomes)
        self.proc_state = proc_state
        self.requests: List[Any] = []
        self.version_checks: List[Any] = []

    def get_processor(self, request: Any, timeout: Any = None) -> Any:
        self.version_checks.append(request)
        return SimpleNamespace(state=SimpleNamespace(name=self.proc_state))

    def get_processor_version(self, request: Any, timeout: Any = None) -> Any:
        self.version_checks.append(request)
        return SimpleNamespace(state=SimpleNamespace(name=self.proc_state))

    def process_document(self, request: Any, timeout: Any = None) -> Any:
        self.requests.append(request)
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
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 Phase 4B tests.")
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
# LEVEL 1: Usability Gate, PDF Extraction Contract, DocAI Error Mapping & Config
# ---------------------------------------------------------------------------


def test_l1_conservative_usability_gate_rejects_visual_lokmat_and_corrupt_text() -> None:
    # 1. Empty / blank
    assert evaluate_native_text_usability("   \n\t ").reason_code == TextUsabilityReasonCode.EMPTY_TEXT

    # 2. Sparse header only
    sparse = evaluate_native_text_usability("लोकमत मुंबई आवृत्ती २०२६ पृष्ठ १")
    assert sparse.usable is False
    assert sparse.reason_code == TextUsabilityReasonCode.INSUFFICIENT_TEXT

    # 3. Corrupted PUA / replacement glyphs
    corrupt = evaluate_native_text_usability(("महाराष्ट्र शासन अहवाल \ufffd \ue001 " * 15))
    assert corrupt.usable is False
    assert corrupt.reason_code == TextUsabilityReasonCode.CORRUPTED_UNICODE_GLYPHS

    # 4. Visual-order Devanagari matra 'ि' corruption (Phase 1 Lokmat false-positive pattern!)
    visual_lokmat_sample = (
        "नागपुर, शुक्रवार, 4 िदसंबर 2026 पिरसीमन िवशेष िरिजजुकी िसब्बल पर िटप्पणी से बवाल "
        "राज्यसभा में हंगामा, माफी पर अड़ा िवपक्ष िवकास प्रकल्प िनयोजन सिमित बैठकीत महत्वपूणर् िनणर्य "
    ) * 3
    visual_dec = evaluate_native_text_usability(visual_lokmat_sample, page_width_pt=985.0, page_height_pt=1559.0)
    assert visual_dec.usable is False
    assert visual_dec.reason_code == TextUsabilityReasonCode.VISUAL_ORDER_DEVANAGARI_CORRUPTION

    # 5. Missing word spaces
    unspaced = evaluate_native_text_usability(("महाराष्ट्रशासनमुंबईविकासप्रकल्पअहवालप्रसिद्धकरण्यातआलाआहे" + " ") * 8)
    assert unspaced.usable is False
    assert unspaced.reason_code == TextUsabilityReasonCode.MISSING_WORD_SPACING

    # 6. Excessive symbol noise
    noisy = evaluate_native_text_usability(("||| --- ### @@@ *** $$$ %%% ^^^ &&& === +++ " * 10))
    assert noisy.usable is False
    assert noisy.reason_code == TextUsabilityReasonCode.EXCESSIVE_SYMBOL_NOISE

    # 7. Fragmented column dump (valid consonants/letters isolated into single-char tokens)
    fragmented = evaluate_native_text_usability("\n".join(["म र ह स क त"] * 25))
    assert fragmented.usable is False
    assert fragmented.reason_code == TextUsabilityReasonCode.FRAGMENTED_LAYOUT

    # 8. Low density on full broadsheet (passes char/word floor ~165 chars / 22 words, tiny density vs 985x1559 pt)
    tiny_masthead = (
        "महाराष्ट्र राज्य माहिती जनसंपर्क महासंचालनालय मुंबई आवृत्ती आजच्या ठळक बातम्या विकास प्रकल्प प्रशासन अहवाल बैठक नियोजन समिती निर्णय प्रसिद्ध करण्यात आला आहे "
    )
    low_density = evaluate_native_text_usability(tiny_masthead, page_width_pt=985.0, page_height_pt=1559.0)
    assert low_density.usable is False
    assert low_density.reason_code == TextUsabilityReasonCode.LOW_TEXT_DENSITY

    # 9. Clean logical Marathi broadsheet page passes all checks
    clean_marathi = (
        "महाराष्ट्र शासनाच्या माहिती व जनसंपर्क महासंचालनालयामार्फत राज्यातील सर्व जिल्हा कार्यालयांचा "
        "दैनिक विकास आढावा प्रसिद्ध करण्यात आला. नागरिकांसाठी डिजिटल सेवा केंद्रांचे जाळे अधिक सक्षम केले जाणार आहे. "
    ) * 6
    clean_dec = evaluate_native_text_usability(clean_marathi, page_width_pt=985.0, page_height_pt=1559.0)
    assert clean_dec.usable is True
    assert clean_dec.reason_code == TextUsabilityReasonCode.USABLE


def test_l1_config_defaults_opt_in_guards_and_docai_serialization() -> None:
    defaults = Settings()
    assert defaults.NEWSPAPER_PIPELINE_ENABLED is False
    assert defaults.NEWSPAPER_OCR_ENGINE == "mock"
    assert defaults.NEWSPAPER_OCR_EXTERNAL_ENABLED is False
    assert defaults.NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED is True
    assert defaults.DOCUMENT_AI_LOCATION == "asia-south1"

    # External disabled -> fail closed even if pipeline is enabled
    docai_cfg = DocumentAIConfig(
        project_id="demo-proj",
        location="asia-south1",
        processor_id="proc123",
        processor_version="pretrained-ocr-v2.1-2024-08-07",
        external_enabled=False,
    )
    engine = DocumentAIOCREngine(
        config=docai_cfg,
        payload_loader=lambda _r: (b"fake", "application/pdf"),
        client=_MockDocAIClient([]),
        settings=Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_OCR_EXTERNAL_ENABLED=False),
    )
    req = PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=uuid.uuid4(),
        page_number=2,
        publication_code="loksatta",
        edition_code="mumbai",
        publish_date=date(2026, 12, 14),
        original_asset_key="originals/loksatta/2026/12/14/mumbai/abc.pdf",
        original_sha256="a" * 64,
        language="mr",
    )
    with pytest.raises(NonRetryableOCRError) as exc:
        engine.process_page(req)
    assert exc.value.error_code == "EXTERNAL_OCR_DISABLED"

    # Error classification matrix
    class DeadlineExceeded(Exception):
        pass

    class ServiceUnavailable(Exception):
        pass

    class ResourceExhausted(Exception):
        pass

    class PermissionDenied(Exception):
        pass

    class Unauthenticated(Exception):
        pass

    class InvalidArgument(Exception):
        pass

    assert isinstance(map_document_ai_error(DeadlineExceeded("timed out")), RetryableOCRError)
    assert isinstance(map_document_ai_error(ServiceUnavailable("503")), RetryableOCRError)
    assert map_document_ai_error(ResourceExhausted("429")).retry_after_seconds == 30
    assert isinstance(map_document_ai_error(PermissionDenied("403")), NonRetryableOCRError)
    assert isinstance(map_document_ai_error(Unauthenticated("401")), NonRetryableOCRError)
    assert isinstance(map_document_ai_error(InvalidArgument("bad page")), NonRetryableOCRError)

    # Ordered text extraction preserves API anchor order + NFC
    doc = SimpleNamespace(
        text="पहिले वाक्य दुसरे e\u0301",
        pages=[
            SimpleNamespace(
                layout=SimpleNamespace(
                    confidence=0.96,
                    text_anchor=SimpleNamespace(
                        text_segments=[
                            SimpleNamespace(start_index=0, end_index=12),
                            SimpleNamespace(start_index=12, end_index=20),
                        ]
                    ),
                ),
                tokens=[],
            )
        ],
    )
    txt, conf, n_pages = extract_ordered_text_and_confidence(doc)
    assert txt == "पहिले वाक्य दुसरे e\u0301"
    assert conf == 0.96
    assert n_pages == 1


def test_l1_marathi_benchmark_pilot_readiness_blocks_missing_samples_and_hindi() -> None:
    benchmarks_root = Path(__file__).resolve().parent.parent / "benchmarks"
    if str(benchmarks_root) not in sys.path:
        sys.path.insert(0, str(benchmarks_root))
    from newspaper_ocr.evaluation.manifest import DatasetManifest, SampleManifestEntry
    from newspaper_ocr.scripts.run_marathi_pilot import (
        estimate_document_ai_cost_usd,
        evaluate_marathi_pilot_readiness,
    )

    # Verify verified Document AI pricing helper ($1.50/1k standard above 1k free tier)
    assert estimate_document_ai_cost_usd(500, include_free_tier=True) == 0.0
    assert estimate_document_ai_cost_usd(2000, include_free_tier=True) == 1.50
    assert estimate_document_ai_cost_usd(12, include_free_tier=False) == 0.018

    manifest = DatasetManifest(
        dataset_name="incomplete_test",
        authorization_owner="DGIPR",
        license_or_permission_ref="PENDING",
        samples=[
            SampleManifestEntry(
                sample_id="s1",
                profile="page_a",
                publication="Lokmat Samachar",
                edition_date="2026-12-04",
                page_number=2,
                authorization_ref="HINDI-ONLY",
                pdf_path=Path("dummy.pdf"),
                sha256="a" * 64,
                pdf_type="hybrid",
                reference_text_path=None,
            )
        ],
        manifest_dir=Path("."),
    )
    res = evaluate_marathi_pilot_readiness(manifest)
    assert res["status"] == "BLOCKED"
    assert any("Hindi/Devanagari layout data only" in r for r in res["blocked_reasons"])


def test_l1_pypdfium2_backend_fails_closed_when_uninstalled_and_main_reqs_untouched() -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    req_txt = (backend_dir / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "google-cloud-documentai" not in req_txt
    assert "pymupdf" not in req_txt
    worker_req = (backend_dir / "requirements-newspaper-worker.txt").read_text(encoding="utf-8").lower()
    assert "pypdfium2" in worker_req
    assert "google-cloud-documentai" in worker_req

    if "pypdfium2" not in sys.modules:
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            with pytest.raises(NonRetryableOCRError) as exc:
                PyPDFium2TextBackend().extract_page_text(_make_synthetic_pdf(1), 1)
            assert exc.value.error_code == "PDF_EXTRACTOR_UNAVAILABLE"


# ---------------------------------------------------------------------------
# LEVEL 2 & LEVEL 4: PG16 Integration + PDF_TEXT / OCR Fallback E2E Workflow
# ---------------------------------------------------------------------------


def test_l2_docai_adapter_retry_and_permanent_failure_with_pg16(pg16_engine, tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "l2_docai")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_OCR_EXTERNAL_ENABLED=True,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=5,
    )

    class ServiceUnavailable(Exception):
        pass

    class PermissionDenied(Exception):
        pass

    pdf_bytes = _make_synthetic_pdf(page_count=2)
    bundle = DirectUploadAdapter().acquire(
        publication_code=f"sakal_p4b_{uuid.uuid4().hex[:6]}",
        publication_name="Sakal P4B",
        edition_code="pune-docai",
        publish_date=date(2026, 12, 14),
        filename="sakal.pdf",
        payload=pdf_bytes,
    )
    with Session(pg16_engine) as s:
        outcome = NewspaperAcquisitionService(settings=cfg).register_bundle(s, storage, bundle)
        s.commit()
        pages = {
            p.page_number: p.id
            for p in s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)).scalars().all()
        }

    ok_doc = SimpleNamespace(
        document=SimpleNamespace(
            text="सकाळ पुणे आवृत्ती बातमी मजकूर",
            pages=[
                SimpleNamespace(
                    layout=SimpleNamespace(
                        confidence=0.94,
                        text_anchor=SimpleNamespace(text_segments=[SimpleNamespace(start_index=0, end_index=29)]),
                    ),
                    tokens=[],
                )
            ],
        )
    )
    mock_client = _MockDocAIClient([ServiceUnavailable("503 transient"), ok_doc, PermissionDenied("forbidden")])
    docai_engine = DocumentAIOCREngine(
        config=DocumentAIConfig(
            project_id="dgipr-test",
            location="asia-south1",
            processor_id="ocr-ent-001",
            processor_version="pretrained-ocr-v2.1-2024-08-07",
            external_enabled=True,
        ),
        storage=storage,
        client=mock_client,
        settings=cfg,
    )
    processor = NewspaperPageProcessor()
    t0 = datetime.now(timezone.utc)

    with Session(pg16_engine) as s:
        # Page 1 Attempt 1 -> 503 RetryableOCRError -> RETRY_ELIGIBLE
        r1_fail = processor.process_page(s, storage, docai_engine, page_id=pages[1], settings=cfg, claim_now=t0)
        assert r1_fail.outcome == "retry_scheduled"
        assert r1_fail.next_outbox_job_id is not None

        # Page 1 Attempt 2 -> succeeds & persists NFC Document AI text
        r1_ok = processor.process_page(
            s, storage, docai_engine, page_id=pages[1], job_id=r1_fail.next_outbox_job_id, settings=cfg, claim_now=t0
        )
        assert r1_ok.outcome == "completed"
        p1_row = s.get(NewspaperPage, pages[1])
        assert p1_row is not None
        assert p1_row.extraction_method == NewspaperExtractionMethod.OCR.value
        assert p1_row.ocr_engine == "google_document_ai"
        assert p1_row.confidence == 0.94
        assert p1_row.rendered_image_key is None  # zero fabricated PNGs
        assert len(mock_client.version_checks) == 1  # cached availability check

        # Page 2 -> 403 PermissionDenied -> immediate FAILED without retry
        r2_perm = processor.process_page(s, storage, docai_engine, page_id=pages[2], settings=cfg, claim_now=t0)
        assert r2_perm.outcome == "failed"
        assert r2_perm.edition_status == NewspaperEditionStatus.PARTIAL_FAILURE.value
        s.commit()


def test_l4_e2e_pdf_usable_persistence_and_unusable_ocr_fallback(pg16_engine, tmp_path: Path) -> None:
    """E2E: Page 1 takes PDF_TEXT path directly; Page 2 fails usability gate -> OCR fallback + retry."""
    storage = LocalNewspaperStorage(tmp_path / "l4_p4b_e2e")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(storage.root_dir),
        NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=True,
        NEWSPAPER_OCR_MAX_ATTEMPTS=3,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=5,
    )
    pdf_bytes = _make_synthetic_pdf(page_count=2)
    bundle = DirectUploadAdapter().acquire(
        publication_code=f"loksatta_p4b_{uuid.uuid4().hex[:6]}",
        publication_name="Loksatta P4B",
        edition_code="mumbai-pdf-gate",
        publish_date=date(2026, 12, 14),
        filename="loksatta_2p.pdf",
        payload=pdf_bytes,
    )

    clean_marathi = (
        "महाराष्ट्र शासनाच्या डिजिटल मीडिया संकलनामध्ये लोकसत्ता मुंबई आवृत्तीतील सर्व मुख्य बातम्या "
        "स्पष्ट व अचूक युनिकोड मजकुरात उपलब्ध आहेत. प्रशासन आणि नागरिकांसाठी महत्त्वाची माहिती."
    ) * 5
    corrupted_visual_hindi_style = (
        "नागपुर, शुक्रवार, 4 िदसंबर 2026 पिरसीमन िवशेष िरिजजुकी िसब्बल पर िटप्पणी " * 6
    )

    extractor = NativePDFTextExtractor(
        backend=_StubPDFTextBackend(
            {
                1: (clean_marathi, 985.0, 1559.0),
                2: (corrupted_visual_hindi_style, 985.0, 1559.0),
            }
        )
    )
    fallback_engine = DeterministicMockOCREngine(
        attempt_behaviors={
            (2, 1): MockPageBehavior(action="retryable_error", error_code="MOCK_OCR_BUSY"),
        }
    )

    dispatcher = NewspaperOutboxDispatcher()
    processor = NewspaperPageProcessor()
    with Session(pg16_engine) as s:
        outcome = NewspaperAcquisitionService(settings=cfg).register_bundle(s, storage, bundle)
        s.commit()
        pages = {
            p.page_number: p.id
            for p in s.execute(select(NewspaperPage).where(NewspaperPage.edition_id == outcome.edition_id)).scalars().all()
        }

    t0 = datetime.now(timezone.utc)
    published: List[Tuple[uuid.UUID, uuid.UUID]] = []
    with Session(pg16_engine) as s:
        d_sum = dispatcher.dispatch_pending_jobs(
            s,
            publisher=lambda j, tid: (published.append((j.page_id, j.id)) or tid),
            edition_id=outcome.edition_id,
            settings=cfg,
            now=t0,
        )
        assert d_sum.dispatched_jobs == 2
        jobs_by_page = dict(published)

        # Page 1: Native PDF usable -> persisted as PDF_TEXT directly without calling Mock OCR
        r1 = processor.process_page(
            s,
            storage,
            fallback_engine,
            page_id=pages[1],
            job_id=jobs_by_page[pages[1]],
            settings=cfg,
            pdf_extractor=extractor,
            claim_now=t0,
        )
        assert r1.outcome == "completed"
        p1 = s.get(NewspaperPage, pages[1])
        assert p1 is not None
        assert p1.extraction_method == NewspaperExtractionMethod.PDF_TEXT.value
        assert p1.ocr_engine == "stub_pdf_text"
        assert p1.confidence is None
        assert MOCK_TEXT_BANNER not in (p1.ocr_text or "")

        # Page 2: Visual-order corruption rejected by gate -> routed to fallback Mock OCR -> transient fail -> retry succeeds
        r2_fail = processor.process_page(
            s,
            storage,
            fallback_engine,
            page_id=pages[2],
            job_id=jobs_by_page[pages[2]],
            settings=cfg,
            pdf_extractor=extractor,
            claim_now=t0,
        )
        assert r2_fail.outcome == "retry_scheduled"
        assert r2_fail.next_outbox_job_id is not None

        r2_ok = processor.process_page(
            s,
            storage,
            fallback_engine,
            page_id=pages[2],
            job_id=r2_fail.next_outbox_job_id,
            settings=cfg,
            pdf_extractor=extractor,
            claim_now=t0,
        )
        assert r2_ok.outcome == "completed"
        assert r2_ok.edition_status == NewspaperEditionStatus.COMPLETED.value
        p2 = s.get(NewspaperPage, pages[2])
        assert p2 is not None
        assert p2.extraction_method == NewspaperExtractionMethod.MOCK.value
        assert p2.ocr_engine == "deterministic_mock_ocr"
        assert MOCK_TEXT_BANNER in (p2.ocr_text or "")
        s.commit()
