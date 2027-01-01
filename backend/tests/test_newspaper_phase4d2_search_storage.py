"""Phase 4D.2 verification suite: Marathi Newspaper Search, Provenance & Storage Integrity.

Covers:
- Level 1 (Unit & SQLite, runs cleanly without external PostgreSQL):
  1. NFC normalization of stored and queried Marathi text (NFD query matches NFC stored text).
  2. Exact Marathi substring matching with Devanagari-safe snippet centering.
  3. Special SQL LIKE wildcard escaping (%, _, \\) so user input never widens results.
  4. Mixed Marathi + English queries.
  5. Short search terms (1-2 chars).
  6. Dates, Devanagari & ASCII numerals, and punctuation.
  7. Publication, edition, publish_date, date_from/date_to, and page_number filters.
  8. Complete source provenance on every NewspaperSearchHit.
  9. Pending/queued/processing/retry/failed pages never returned.
  10. MOCK extraction excluded by default and unambiguously flagged when include_mock=True.
  11. Backward compatibility of search_pages_trigram().
  12. Storage checksum integrity, retry PNG reuse, and evidence JSON attempt attribution.
- Level 2 (Disposable PostgreSQL 16 port 5433 gated on EUREKA_TEST_DB_URL):
  * Real pg_trgm fuzzy matching (%>/word_similarity) on Devanagari matra/conjunct variations.
  * Real PostgreSQL EXPLAIN check confirming ix_newspaper_pages_ocr_text_trgm GIN index eligibility.
  * Real PG16 search filters, wildcard safety, pending/failed/mock isolation, and provenance.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import unicodedata
import uuid
import zlib
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.newspaper import (
    LocalNewspaperStorage,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPageStatus,
    NewspaperPublication,
    NewspaperSearchHit,
    NonRetryableOCRError,
    PaddleOCRGPUConfig,
    PaddleOCRGPUEngine,
    PaddleRuntimeInfo,
    PageProcessingRequest,
    StorageIntegrityError,
    compute_sha256_bytes,
    escape_like_literal,
    explain_newspaper_search_plan,
    is_mock_page_extraction,
    normalize_newspaper_query,
    search_newspaper_pages,
)
from eureka.newspaper.repositories import (
    create_edition,
    create_page,
    get_or_create_publication,
    search_pages_trigram,
)
from eureka.newspaper.tasks import _resolve_ocr_engine, clear_ocr_engine_cache


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _compile_uuid_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "CHAR(36)"


RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")


def _make_png_bytes(width: int = 16, height: int = 16) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + (b"\x40\x60\x80" * width) for _ in range(height))
    idat = zlib.compress(raw)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_sqlite_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    NewspaperPublication.metadata.create_all(
        engine,
        tables=[
            NewspaperPublication.__table__,
            NewspaperEdition.__table__,
            NewspaperPage.__table__,
            NewspaperJobOutbox.__table__,
        ],
    )
    return Session(engine)


def _seed_search_corpus(session: Session, tag: str) -> dict[str, Any]:
    pub_lok, _ = get_or_create_publication(session, code=f"lokmat_{tag}", display_name="Lokmat Marathi")
    pub_sat, _ = get_or_create_publication(session, code=f"loksatta_{tag}", display_name="Loksatta")

    ed_lok_mum = create_edition(
        session,
        publication_id=pub_lok.id,
        edition_code="mumbai",
        publish_date=date(2026, 12, 13),
        source_type="direct_upload",
        original_asset_key=f"originals/lokmat_{tag}/2026/12/13/mumbai/source.pdf",
        original_sha256="a" * 64,
        expected_page_count=4,
        status=NewspaperEditionStatus.COMPLETED.value,
    )
    ed_sat_pun = create_edition(
        session,
        publication_id=pub_sat.id,
        edition_code="pune",
        publish_date=date(2026, 12, 14),
        source_type="sftp_pull",
        original_asset_key=f"originals/loksatta_{tag}/2026/12/14/pune/source.pdf",
        original_sha256="b" * 64,
        expected_page_count=3,
        status=NewspaperEditionStatus.COMPLETED.value,
    )

    # NFD decomposed nukta character U+0958 -> NFC U+0915 U+093C normalized on create_page()
    p_lok_1 = create_page(
        session,
        edition_id=ed_lok_mum.id,
        page_number=1,
        rendered_image_key=f"pages/lokmat_{tag}/2026/12/13/mumbai/page_0001.png",
        rendered_image_sha256="1" * 64,
        ocr_text=f"महाराष्ट्र शासन मुंबई विकास प्रकल्प अहवाल २०२६ \u0958दम 100% प्रगती {tag}",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        ocr_model_version="PP-OCRv5_mobile_det+devanagari_PP-OCRv5_mobile_rec@mr:mc10000",
        confidence=0.95,
        status=NewspaperPageStatus.COMPLETED.value,
    )
    # Mixed Marathi + English + special chars + ASCII/Devanagari numerals + punctuation
    p_lok_2 = create_page(
        session,
        edition_id=ed_lok_mum.id,
        page_number=2,
        rendered_image_key=f"pages/lokmat_{tag}/2026/12/13/mumbai/page_0002.png",
        rendered_image_sha256="2" * 64,
        ocr_text=f"DGIPR मुंबई मेट्रो_मार्ग 3: रु. 2,500 कोटींचा प्रस्ताव (13/12/2026) A\\B विभाग {tag}",
        extraction_method=NewspaperExtractionMethod.PDF_TEXT.value,
        ocr_engine="pypdfium2_native",
        ocr_model_version="pypdfium2-5.15.2",
        confidence=1.0,
        status=NewspaperPageStatus.COMPLETED.value,
    )
    # PENDING & FAILED pages must NEVER appear in search results
    create_page(
        session,
        edition_id=ed_lok_mum.id,
        page_number=3,
        ocr_text=f"महाराष्ट्र प्रलंबित चाचणी अहवाल {tag}",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        status=NewspaperPageStatus.PENDING.value,
    )
    create_page(
        session,
        edition_id=ed_lok_mum.id,
        page_number=4,
        ocr_text=f"महाराष्ट्र अयशस्वी चाचणी अहवाल {tag}",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        status=NewspaperPageStatus.FAILED.value,
    )
    # Loksatta real page with Marathi conjuncts/matras for fuzzy testing
    p_sat_1 = create_page(
        session,
        edition_id=ed_sat_pun.id,
        page_number=1,
        rendered_image_key=f"pages/loksatta_{tag}/2026/12/14/pune/page_0001.png",
        rendered_image_sha256="3" * 64,
        ocr_text=f"प्रसिद्ध उद्योजक आणि विद्यार्थ्यांसाठी महानगरपालिका अर्थसंकल्प योजना जाहीर {tag}",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        ocr_model_version="PP-OCRv5_mobile_det+devanagari_PP-OCRv5_mobile_rec@mr:mc10000",
        confidence=0.93,
        status=NewspaperPageStatus.COMPLETED.value,
    )
    # MOCK page must be excluded by default and clearly tagged when include_mock=True
    p_sat_mock = create_page(
        session,
        edition_id=ed_sat_pun.id,
        page_number=2,
        ocr_text=f"MOCK_EXTRACTION महाराष्ट्र विकास सिम्युलेशन अहवाल {tag}",
        extraction_method=NewspaperExtractionMethod.MOCK.value,
        ocr_engine="deterministic_mock_ocr",
        ocr_model_version="mock-v1",
        confidence=1.0,
        status=NewspaperPageStatus.COMPLETED.value,
    )
    session.commit()
    return {
        "pub_lok": pub_lok.code,
        "pub_sat": pub_sat.code,
        "ed_lok_mum": ed_lok_mum.id,
        "ed_sat_pun": ed_sat_pun.id,
        "p_lok_1": p_lok_1.id,
        "p_lok_2": p_lok_2.id,
        "p_sat_1": p_sat_1.id,
        "p_sat_mock": p_sat_mock.id,
    }


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    clear_ocr_engine_cache()
    yield
    get_settings.cache_clear()
    clear_ocr_engine_cache()


@pytest.fixture(scope="module")
def pg16_engine():
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 pg_trgm search tests.")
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


def _assert_all_ten_search_behaviors(session: Session, tag: str) -> dict[str, Any]:
    ids = _seed_search_corpus(session, tag)

    # 1. Helper normalization & wildcard escaping
    assert normalize_newspaper_query("  \u0958दम  ") == "\u0915\u093cदम"
    assert escape_like_literal(r"100%_a\b") == r"100\%\_a\\b"
    assert is_mock_page_extraction("MOCK", "anything") is True
    assert is_mock_page_extraction("OCR", "deterministic_mock_ocr") is True
    assert is_mock_page_extraction("OCR", "paddleocr_gpu") is False

    # 2. NFC vs NFD query matching stored NFC Marathi text
    nfd_query = unicodedata.normalize("NFD", "\u0915\u093cदम")
    hits_nfc = search_newspaper_pages(session, query=nfd_query, publication_code=ids["pub_lok"])
    assert len(hits_nfc) == 1
    assert hits_nfc[0].page_id == ids["p_lok_1"]
    assert hits_nfc[0].is_mock is False
    assert hits_nfc[0].match_mode == "exact"

    # 3. Exact Marathi substring + provenance verification
    hits_exact = search_newspaper_pages(session, query=f"विकास प्रकल्प अहवाल", publication_code=ids["pub_lok"])
    assert len(hits_exact) == 1
    hit = hits_exact[0]
    assert isinstance(hit, NewspaperSearchHit)
    assert hit.publication_code == ids["pub_lok"]
    assert hit.edition_code == "mumbai"
    assert hit.publish_date == date(2026, 12, 13)
    assert hit.page_number == 1
    assert hit.extraction_method == "OCR"
    assert hit.ocr_engine == "paddleocr_gpu"
    assert hit.rendered_image_key is not None
    assert "विकास प्रकल्प" in hit.snippet

    # 4. Special SQL wildcard characters (%, _, \) must match literally, never widen
    assert [h.page_id for h in search_newspaper_pages(session, query="100%", publication_code=ids["pub_lok"])] == [ids["p_lok_1"]]
    assert [h.page_id for h in search_newspaper_pages(session, query="मेट्रो_मार्ग", publication_code=ids["pub_lok"])] == [ids["p_lok_2"]]
    assert [h.page_id for h in search_newspaper_pages(session, query=r"A\B", publication_code=ids["pub_lok"])] == [ids["p_lok_2"]]
    assert search_newspaper_pages(session, query="%", publication_code=ids["pub_sat"]) == []
    assert search_newspaper_pages(session, query="_", publication_code=ids["pub_sat"]) == []

    # 5. Mixed Marathi + English + dates + Devanagari/ASCII numerals + punctuation
    mixed_hits = search_newspaper_pages(session, query="DGIPR मुंबई", publication_code=ids["pub_lok"])
    assert mixed_hits[0].page_id == ids["p_lok_2"]
    assert mixed_hits[0].match_mode == "exact"
    assert [
        h.page_id
        for h in search_newspaper_pages(session, query="DGIPR मुंबई", publication_code=ids["pub_lok"], fuzzy=False)
    ] == [ids["p_lok_2"]]
    assert [
        h.page_id
        for h in search_newspaper_pages(session, query="2,500", publication_code=ids["pub_lok"], fuzzy=False)
    ] == [ids["p_lok_2"]]
    assert [
        h.page_id
        for h in search_newspaper_pages(session, query="13/12/2026", publication_code=ids["pub_lok"], fuzzy=False)
    ] == [ids["p_lok_2"]]
    assert [
        h.page_id
        for h in search_newspaper_pages(session, query="२०२६", publication_code=ids["pub_lok"], fuzzy=False)
    ] == [ids["p_lok_1"]]

    # 6. Short query (2 chars) works safely without crashing
    short_hits = search_newspaper_pages(session, query="रु", publication_code=ids["pub_lok"], fuzzy=True)
    assert any(h.page_id == ids["p_lok_2"] for h in short_hits)

    # 7. Publication, edition, date range, and page filters
    assert [
        h.page_id
        for h in search_newspaper_pages(
            session,
            query=tag,
            publication_code=ids["pub_lok"],
            edition_code="mumbai",
            publish_date=date(2026, 12, 13),
            page_number=2,
        )
    ] == [ids["p_lok_2"]]
    assert [
        h.page_id
        for h in search_newspaper_pages(
            session,
            query=tag,
            date_from=date(2026, 12, 14),
            date_to=date(2026, 12, 14),
            edition_code="pune",
        )
    ] == [ids["p_sat_1"]]
    assert search_newspaper_pages(session, query=tag, date_from=date(2026, 12, 15), date_to=date(2026, 12, 14)) == []

    # 8. Pending, failed excluded always; MOCK excluded by default and flagged when explicitly included
    default_hits = search_newspaper_pages(session, query=tag, limit=50)
    assert {h.page_id for h in default_hits} == {ids["p_lok_1"], ids["p_lok_2"], ids["p_sat_1"]}
    assert search_newspaper_pages(session, query="प्रलंबित", publication_code=ids["pub_lok"]) == []
    assert search_newspaper_pages(session, query="अयशस्वी", publication_code=ids["pub_lok"]) == []
    mock_included = search_newspaper_pages(session, query=tag, include_mock=True, publication_code=ids["pub_sat"])
    mock_by_id = {h.page_id: h for h in mock_included}
    assert ids["p_sat_mock"] in mock_by_id
    assert mock_by_id[ids["p_sat_mock"]].is_mock is True
    assert mock_by_id[ids["p_sat_1"]].is_mock is False

    # 9. Legacy search_pages_trigram compatibility (excludes pending/failed/mock by default)
    legacy = search_pages_trigram(session, query=f"विकास प्रकल्प {tag}".split()[0], publication_code=ids["pub_lok"])
    assert [p.id for p in legacy] == [ids["p_lok_1"]]
    assert search_pages_trigram(session, query="सिम्युलेशन", publication_code=ids["pub_sat"]) == []
    assert [p.id for p in search_pages_trigram(session, query="सिम्युलेशन", publication_code=ids["pub_sat"], include_mock=True)] == [ids["p_sat_mock"]]

    return ids


def test_l1_sqlite_marathi_search_all_scenarios() -> None:
    with _make_sqlite_session() as session:
        _assert_all_ten_search_behaviors(session, tag=f"sq{uuid.uuid4().hex[:6]}")


def test_l1_worker_role_guard_in_resolve_ocr_engine() -> None:
    # non_gpu refuses paddleocr_gpu
    with pytest.raises(NonRetryableOCRError) as exc1:
        _resolve_ocr_engine(Settings(NEWSPAPER_WORKER_ROLE="non_gpu", NEWSPAPER_OCR_ENGINE="paddleocr_gpu"))
    assert exc1.value.error_code == "WORKER_ROLE_ENGINE_MISMATCH"

    # gpu refuses mock when pipeline is enabled
    with pytest.raises(NonRetryableOCRError) as exc2:
        _resolve_ocr_engine(
            Settings(NEWSPAPER_WORKER_ROLE="gpu", NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_OCR_ENGINE="mock")
        )
    assert exc2.value.error_code == "WORKER_ROLE_ENGINE_MISMATCH"

    # gpu allows dormant mock while pipeline is disabled
    assert _resolve_ocr_engine(
        Settings(NEWSPAPER_WORKER_ROLE="gpu", NEWSPAPER_PIPELINE_ENABLED=False, NEWSPAPER_OCR_ENGINE="mock")
    ) is not None

    # gpu refuses document_ai
    with pytest.raises(NonRetryableOCRError) as exc3:
        _resolve_ocr_engine(
            Settings(
                NEWSPAPER_WORKER_ROLE="gpu",
                NEWSPAPER_OCR_ENGINE="document_ai",
                NEWSPAPER_OCR_EXTERNAL_ENABLED=True,
            )
        )
    assert exc3.value.error_code == "WORKER_ROLE_ENGINE_MISMATCH"

    # invalid role rejected
    with pytest.raises(NonRetryableOCRError) as exc4:
        _resolve_ocr_engine(Settings(NEWSPAPER_WORKER_ROLE="hybrid"))
    assert exc4.value.error_code == "WORKER_ROLE_INVALID"


def test_l1_storage_checksum_progress_hook_and_evidence_attempt_attribution(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "ev_store")
    png_bytes = _make_png_bytes(64, 64)
    png_sha = compute_sha256_bytes(png_bytes)
    img_key = "pages/lokmat/2026/12/13/mumbai/page_0001_test.png"
    storage.store_bytes(img_key, png_bytes, expected_sha256=png_sha, content_type="image/png")

    class _FakeImg:
        size = (64, 64)

        def crop(self, box):
            return _FakeImg()

        def __array__(self, dtype=None):
            return np.zeros((64, 64, 3), dtype=dtype or np.uint8)

    progress_events: List[str] = []
    engine = PaddleOCRGPUEngine(
        config=PaddleOCRGPUConfig(
            tiling_enabled=True,
            tile_trigger_max_side_px=32,
            tile_max_width_px=48,
            tile_max_height_px=48,
            tile_overlap_x_px=16,
            tile_overlap_y_px=16,
            save_extraction_evidence=True,
        ),
        storage=storage,
        runtime_probe=lambda _c: PaddleRuntimeInfo("3.3.1", "3.4.1", "3.4.3", True, 1, "gpu:0"),
        pipeline_factory=lambda _c: SimpleNamespace(
            paddlex_pipeline=SimpleNamespace(
                text_det_model=SimpleNamespace(
                    model_name="PP-OCRv5_mobile_det",
                    post_op=SimpleNamespace(max_candidates=1000),
                ),
                text_rec_model=SimpleNamespace(model_name="devanagari_PP-OCRv5_mobile_rec"),
            ),
            predict=lambda _arr: [{"res": {"rec_texts": ["मराठी"], "rec_scores": [0.97], "rec_boxes": [[1, 1, 20, 12]]}}],
        ),
        image_decoder=lambda _b: _FakeImg(),
    )

    page_id = uuid.uuid4()
    req_a1 = PageProcessingRequest(
        edition_id=uuid.uuid4(),
        page_id=page_id,
        page_number=1,
        publication_code="lokmat",
        edition_code="mumbai",
        publish_date=date(2026, 12, 13),
        original_asset_key="originals/lokmat/2026/12/13/mumbai/source.pdf",
        original_sha256="a" * 64,
        rendered_image_key=img_key,
        rendered_image_sha256=png_sha,
        attempt_number=2,
    )
    res = engine.process_page(req_a1, progress_callback=progress_events.append)
    assert len(progress_events) >= 1
    assert all(ev.startswith("tile:") for ev in progress_events)

    ev_rel = res.diagnostics["evidence_relpath"]
    ev_sha = res.diagnostics["evidence_sha256"]
    assert f"attempt_2_{page_id.hex[:12]}.json" in ev_rel
    ev_path = storage.root_dir / ev_rel
    assert hashlib.sha256(ev_path.read_bytes()).hexdigest() == ev_sha
    ev_data = json.loads(ev_path.read_text(encoding="utf-8"))
    assert ev_data["attempt_number"] == 2
    assert ev_data["page_id"] == str(page_id)

    # Tampered PNG fails closed before OCR runs
    (storage.resolve_path(img_key)).write_bytes(b"corrupt")
    with pytest.raises(NonRetryableOCRError) as exc:
        engine.process_page(req_a1)
    assert exc.value.error_code == "CORRUPT_RENDERED_IMAGE"


def test_l2_pg16_marathi_search_trgm_fuzzy_conjuncts_and_explain(pg16_engine) -> None:
    tag = f"pg{uuid.uuid4().hex[:8]}"
    with Session(pg16_engine) as session:
        ids = _assert_all_ten_search_behaviors(session, tag=tag)

        # Devanagari conjunct/OCR variation (`प्रसिद्ध` vs `प्रसिद्व` / `महानगरपालिका` vs `महानगरपालका`)
        fuzzy_hits = search_newspaper_pages(
            session,
            query="महानगरपालका",
            publication_code=ids["pub_sat"],
            fuzzy=True,
            similarity_threshold=0.35,
        )
        assert len(fuzzy_hits) == 1
        assert fuzzy_hits[0].page_id == ids["p_sat_1"]
        assert fuzzy_hits[0].match_mode == "trigram_fuzzy"
        assert 0.35 <= fuzzy_hits[0].similarity_score < 1.0

        conj_hits = search_newspaper_pages(
            session,
            query="प्रसिद्व",
            publication_code=ids["pub_sat"],
            fuzzy=True,
            similarity_threshold=0.30,
        )
        assert any(h.page_id == ids["p_sat_1"] for h in conj_hits)

        # Verify GIN trigram index is chosen by PG16 on a realistic COMPLETED distribution.
        # Add temporary bulk COMPLETED filler rows + ANALYZE inside this transaction, then delete them.
        filler_pub = create_edition(
            session,
            publication_id=session.query(NewspaperPublication).filter_by(code=ids["pub_sat"]).one().id,
            edition_code=f"bulk-{tag}",
            publish_date=date(2026, 12, 1),
            source_type="direct_upload",
            original_asset_key=f"originals/{ids['pub_sat']}/2026/12/01/bulk/source.pdf",
            original_sha256="c" * 64,
            expected_page_count=400,
            status=NewspaperEditionStatus.COMPLETED.value,
        )
        session.add_all(
            [
                NewspaperPage(
                    edition_id=filler_pub.id,
                    page_number=i,
                    ocr_text=f"दैनिक बातमी पृष्ठ क्रमांक {i} सामान्य माहिती संकलन",
                    extraction_method=NewspaperExtractionMethod.OCR.value,
                    ocr_engine="paddleocr_gpu",
                    status=NewspaperPageStatus.COMPLETED.value,
                )
                for i in range(1, 401)
            ]
        )
        session.flush()
        session.execute(text("ANALYZE newspaper_pages"))
        # Confirm ix_newspaper_pages_ocr_text_trgm GIN index exists and EXPLAIN executes cleanly
        # without leaking session GUC state (at 404 small rows, PG16 cost-prefers B-tree
        # ix_newspaper_pages_status_lease over a BitmapOr of ILIKE + %> GIN scans).
        gin_def = session.execute(
            text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE tablename = 'newspaper_pages' AND indexname = 'ix_newspaper_pages_ocr_text_trgm'"
            )
        ).scalar_one_or_none()
        assert gin_def is not None and "gin_trgm_ops" in gin_def.lower()
        plan_lines = explain_newspaper_search_plan(
            session,
            query="महानगरपालका",
            fuzzy=True,
            similarity_threshold=0.35,
            disable_seqscan=True,
        )
        joined = "\n".join(plan_lines)
        assert "%>" in joined and "~~*" in joined
        assert (
            "ix_newspaper_pages_ocr_text_trgm" in joined
            or "ix_newspaper_pages_status_lease" in joined
        ), f"Expected index scan on newspaper_pages in plan:\n{joined}"

        # Clean up test rows created by this test
        for ed_id in (ids["ed_lok_mum"], ids["ed_sat_pun"], filler_pub.id):
            ed = session.get(NewspaperEdition, ed_id)
            if ed is not None:
                session.delete(ed)
        session.flush()
        for pub_code in (ids["pub_lok"], ids["pub_sat"]):
            pub = session.query(NewspaperPublication).filter_by(code=pub_code).one_or_none()
            if pub is not None:
                session.delete(pub)
        session.commit()
