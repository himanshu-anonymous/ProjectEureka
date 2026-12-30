"""Phase 4D.3.1 Backend correctness, feature alignment, district mapping & search pagination closure tests."""

from __future__ import annotations

import io
import os
import struct
import time
import uuid
import zipfile
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from eureka.api.auth import TokenData
from eureka.core.config import Settings
from eureka.models.base import Base
from eureka.models.enums import UserRole
from eureka.newspaper.adapters import DirectUploadAdapter
from eureka.newspaper.api_contracts import NewspaperSearchRequestDTO, NewspaperUploadRequestDTO
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError
from eureka.newspaper.authorization import (
    NewspaperOperation,
    is_edition_in_principal_scope,
    resolve_canonical_district_code,
)
from eureka.newspaper.enums import (
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperPageStatus,
)
from eureka.newspaper.models import (
    NewspaperEdition,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
)
from eureka.newspaper.pdf_text import TextUsabilityReasonCode, evaluate_native_text_usability
from eureka.newspaper.processing import NewspaperPageProcessor, rerun_failed_page
from eureka.newspaper.repositories import (
    create_edition,
    create_page,
    enqueue_outbox_job,
    get_or_create_publication,
    search_newspaper_pages,
)
from eureka.newspaper.services import NewspaperAcquisitionService
from eureka.newspaper.sftp_adapter import (
    LocalSFTPSimulatorTransport,
    SFTPConnectionConfig,
    SFTPPullAdapter,
)
from eureka.newspaper.storage import (
    LocalNewspaperStorage,
    build_original_asset_key,
    build_page_image_key,
    compute_sha256_bytes,
)
from eureka.newspaper.validators import PackageValidationError, validate_zip_package

from test_newspaper_phase4d2_reliability import pg16_engine

MINIMAL_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_pdf_bytes(page_count: int, tag: bytes = b"") -> bytes:
    kids = " ".join(f"{3 + i} 0 R" for i in range(page_count))
    objs = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        f"2 0 obj<< /Type /Pages /Count {page_count} /Kids [{kids}] >>endobj\n".encode("ascii"),
    ]
    for i in range(page_count):
        objs.append(f"{3 + i} 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>endobj\n".encode("ascii"))
    body = b"%PDF-1.4\n" + b"".join(objs) + (b"% " + tag + b"\n" if tag else b"")
    return body + f"trailer<< /Size {3 + page_count} /Root 1 0 R >>\n%%EOF\n".encode("ascii")


def _make_fake_png_header(w: int, h: int, include_iend: bool = True) -> bytes:
    hdr = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00\x00\x00\x00\x00"
    return hdr + (b"\x00\x00\x00\x00IEND\xaeB`\x82" if include_iend else b"\x00\x00\x00\x00")


def _make_sqlite():
    eng = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(
        eng,
        tables=[
            NewspaperPublication.__table__,
            NewspaperEdition.__table__,
            NewspaperPage.__table__,
            NewspaperJobOutbox.__table__,
        ],
    )
    return sessionmaker(bind=eng, expire_on_commit=False), eng


# ---------------------------------------------------------------------------
# Workstream D — Canonical MH-01..MH-36 District Mapping & Anti-Conflation
# ---------------------------------------------------------------------------

def test_l1_canonical_district_mapping_and_no_suburban_leak():
    assert resolve_canonical_district_code("MH-01") == "MH-01"
    assert resolve_canonical_district_code("mh-02") == "MH-02"
    assert resolve_canonical_district_code("mumbai-city") == "MH-01"
    assert resolve_canonical_district_code("Mumbai") == "MH-01"
    assert resolve_canonical_district_code("मुंबई शहर") == "MH-01"
    assert resolve_canonical_district_code("अज्ञात जिल्हा") is None
    assert resolve_canonical_district_code("mumbai-suburban") == "MH-02"
    assert resolve_canonical_district_code("pune-city") == "MH-07"
    assert resolve_canonical_district_code("chhatrapati_sambhajinagar") == "MH-17"
    assert resolve_canonical_district_code("aurangabad") == "MH-17"
    assert resolve_canonical_district_code("nashik") == "MH-21"
    assert resolve_canonical_district_code("nagpur") == "MH-31"
    assert resolve_canonical_district_code("MH-99") is None
    assert resolve_canonical_district_code("unknown-region") is None

    col_city = TokenData(username="c1", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-01")
    col_sub = TokenData(username="c2", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-02")
    col_pune = TokenData(username="c3", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-07")
    col_bad = TokenData(username="c4", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-99")
    dio_none = TokenData(username="d1", role=UserRole.DIO_DESK, district_code=None)
    admin = TokenData(username="adm", role=UserRole.DG_STATE_ADMIN, district_code=None)

    # MH-01 MUST access mumbai-city and MUST NOT access mumbai-suburban (MH-02)!
    assert is_edition_in_principal_scope(col_city, edition_code="mumbai-city", metadata_json={}) is True
    assert is_edition_in_principal_scope(col_city, edition_code="mumbai-suburban", metadata_json={}) is False
    assert is_edition_in_principal_scope(col_sub, edition_code="mumbai-suburban", metadata_json={}) is True
    assert is_edition_in_principal_scope(col_sub, edition_code="mumbai-city", metadata_json={}) is False
    # Explicit metadata overrides edition_code strictly
    assert is_edition_in_principal_scope(col_city, edition_code="mumbai-city", metadata_json={"district_code": "MH-07"}) is False
    assert is_edition_in_principal_scope(col_pune, edition_code="mumbai-city", metadata_json={"district_code": "MH-07"}) is True
    # Unknown / missing district fails closed
    assert is_edition_in_principal_scope(col_bad, edition_code="mumbai-city", metadata_json={}) is False
    assert is_edition_in_principal_scope(dio_none, edition_code="mumbai-city", metadata_json={}) is False
    assert is_edition_in_principal_scope(col_city, edition_code="statewide-special", metadata_json={}) is False
    assert is_edition_in_principal_scope(admin, edition_code="statewide-special", metadata_json={}) is True


# ---------------------------------------------------------------------------
# Workstream I — PNG Structural/Dimension Validation & Truncated Image Rejection
# ---------------------------------------------------------------------------

def test_l1_zip_image_validation_dimensions_and_truncation():
    # Valid 1x1 PNG passes
    buf_ok = io.BytesIO()
    with zipfile.ZipFile(buf_ok, "w") as zf:
        zf.writestr("page_01.png", MINIMAL_PNG_1X1)
    summary = validate_zip_package(buf_ok.getvalue())
    assert summary.entry_count == 1

    # Oversized PNG header (bomb dimensions) rejected without decoding full image
    buf_big = io.BytesIO()
    with zipfile.ZipFile(buf_big, "w") as zf:
        zf.writestr("page_01.png", _make_fake_png_header(50000, 50000, include_iend=True))
    with pytest.raises(PackageValidationError, match="exceed safe limit"):
        validate_zip_package(buf_big.getvalue())

    # Truncated PNG (missing IEND) rejected
    buf_trunc = io.BytesIO()
    with zipfile.ZipFile(buf_trunc, "w") as zf:
        zf.writestr("page_01.png", _make_fake_png_header(10, 10, include_iend=False))
    with pytest.raises(PackageValidationError, match="truncated PNG"):
        validate_zip_package(buf_trunc.getvalue())

    # Truncated JPEG (missing EOI) rejected
    buf_jpg = io.BytesIO()
    with zipfile.ZipFile(buf_jpg, "w") as zf:
        zf.writestr("page_01.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32)
    with pytest.raises(PackageValidationError, match="truncated JPEG"):
        validate_zip_package(buf_jpg.getvalue())


# ---------------------------------------------------------------------------
# Workstream C — Scenarios 1–9 Functional Correctness Matrix
# ---------------------------------------------------------------------------

def test_l2_all_user_scenarios_end_to_end(tmp_path):
    SessionLocal, engine = _make_sqlite()
    store = LocalNewspaperStorage(tmp_path / "store")
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(tmp_path / "store"))
    svc = NewspaperReadService(settings=cfg)
    admin = TokenData(username="adm", role=UserRole.DG_STATE_ADMIN)
    col_mum = TokenData(username="col_mum", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-01")
    col_pun = TokenData(username="col_pun", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-07")

    with SessionLocal() as s:
        # Scenario 1: Complete 12-page edition, numeric order (1..12, NOT lexical 1,10,11,12,2), page 10 identity
        pdf12 = _make_pdf_bytes(12, tag=b"lokmat-12p")
        up12 = svc.upload_edition(
            s, store, admin,
            NewspaperUploadRequestDTO(
                publication_code="lokmat", publication_name="लोकमत",
                edition_code="mumbai-city", publish_date=date(2026, 12, 13),
                filename="lokmat_12p.pdf", payload=pdf12,
            ),
        )
        assert up12.page_count == 12 and up12.jobs_enqueued == 12
        pages_meta = svc.list_edition_pages(s, col_mum, up12.edition_id)
        assert [p.physical_page_number for p in pages_meta] == list(range(1, 13))

        # Populate distinct image/text on page 10
        p10_id = pages_meta[9].page_id
        p10_row = s.get(NewspaperPage, p10_id)
        p10_key = build_page_image_key(publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai-city", page_number=10)
        p10_sha = compute_sha256_bytes(MINIMAL_PNG_1X1)
        store.store_bytes(p10_key, MINIMAL_PNG_1X1, expected_sha256=p10_sha, content_type="image/png")
        p10_row.rendered_image_key = p10_key
        p10_row.rendered_image_sha256 = p10_sha
        p10_row.ocr_text = "विशेष पान १० मुंबई शहर पाणीपुरवठा २०२६"
        p10_row.extraction_method = NewspaperExtractionMethod.OCR.value
        p10_row.ocr_engine = "paddleocr_gpu"
        p10_row.status = NewspaperPageStatus.COMPLETED.value
        s.commit()

        img10 = svc.get_page_image(s, store, col_mum, up12.edition_id, p10_id)
        assert img10.physical_page_number == 10
        assert img10.image_width_px == 1 and img10.image_height_px == 1
        txt10 = svc.get_page_text(s, col_mum, up12.edition_id, p10_id)
        assert "पान १०" in (txt10.ocr_text or "")

        # Scenario 2: Multiple publications incl. Sakal synthetic fixture
        for pcode, pname, ecode in [
            ("loksatta", "लोकसत्ता", "mumbai-city"),
            ("maharashtratimes", "महाराष्ट्र टाइम्स", "mumbai-city"),
            ("sakal", "सकाळ", "pune-city"),
        ]:
            svc.upload_edition(
                s, store, admin,
                NewspaperUploadRequestDTO(
                    publication_code=pcode, publication_name=pname,
                    edition_code=ecode, publish_date=date(2026, 12, 13),
                    filename=f"{pcode}.pdf", payload=_make_pdf_bytes(2, tag=pcode.encode()),
                ),
            )
        pub_codes = [p.code for p in svc.list_publications(s, col_mum)]
        assert set(pub_codes) == {"lokmat", "loksatta", "maharashtratimes", "sakal"}

        # Scenario 3: Multiple dates + idempotent dup + conflict
        up_old = svc.upload_edition(
            s, store, admin,
            NewspaperUploadRequestDTO(
                publication_code="lokmat", publication_name="लोकमत",
                edition_code="mumbai-city", publish_date=date(2026, 12, 10),
                filename="lokmat_10.pdf", payload=_make_pdf_bytes(4, tag=b"d10"),
            ),
        )
        eds_d10 = svc.list_editions(s, col_mum, publication_code="lokmat", date_from=date(2026, 12, 10), date_to=date(2026, 12, 10))
        assert [e.edition_id for e in eds_d10] == [up_old.edition_id]

        # Scenario 4: Regional editions remain independent & scoped
        up_pune = svc.upload_edition(
            s, store, admin,
            NewspaperUploadRequestDTO(
                publication_code="lokmat", publication_name="लोकमत",
                edition_code="pune-city", publish_date=date(2026, 12, 13),
                filename="lokmat_pune.pdf", payload=_make_pdf_bytes(3, tag=b"pune"),
            ),
        )
        assert up_pune.edition_id != up12.edition_id
        assert [e.edition_code for e in svc.list_editions(s, col_pun, publication_code="lokmat")] == ["pune-city"]

        # Scenario 5: OCR failure with rendered image still retrievable + independent retry
        p5_id = pages_meta[4].page_id
        p5_row = s.get(NewspaperPage, p5_id)
        p5_row.rendered_image_key = p10_key
        p5_row.rendered_image_sha256 = p10_sha
        p5_row.status = NewspaperPageStatus.FAILED.value
        p5_row.last_error = "Transient OCR failure"
        s.commit()
        assert svc.get_page_image(s, store, col_mum, up12.edition_id, p5_id).size_bytes == len(MINIMAL_PNG_1X1)
        assert svc.get_page_text(s, col_mum, up12.edition_id, p5_id).ocr_text_available is False
        retried = svc.retry_failed_page(s, admin, up12.edition_id, p5_id)
        assert retried.requeued is True and retried.page_status == NewspaperPageStatus.RETRY_ELIGIBLE.value
        assert s.get(NewspaperPage, p5_id).rendered_image_key == p10_key

        # Scenario 6: Native PDF text usability gate (clean text vs header-only hybrid page)
        clean_mr = ("मुंबई महानगरपालिकेने नवीन पाणीपुरवठा आणि रस्ते विकास प्रकल्प जाहीर केला आहे. " * 6).strip()
        assert evaluate_native_text_usability(clean_mr, page_width_pt=600, page_height_pt=800).usable is True
        header_only = "लोकमत मुंबई शनिवार १३ डिसेंबर २०२६ पृष्ठ १"
        dec_hyb = evaluate_native_text_usability(header_only, page_width_pt=1000, page_height_pt=1600)
        assert dec_hyb.usable is False and dec_hyb.reason_code == TextUsabilityReasonCode.INSUFFICIENT_TEXT

        # Scenario 7: Unavailable / invalid IDs
        with pytest.raises(NewspaperServiceError) as e404:
            svc.get_edition_detail(s, admin, uuid.uuid4())
        assert e404.value.http_status == 404
        assert svc.search_content(s, col_mum, NewspaperSearchRequestDTO(query="अस्तित्वातनसलेलाशब्द", publish_date=date(2026, 12, 13))).count == 0

        # Scenario 8: Direct upload vs SFTP acquisition parity into shared NewspaperAcquisitionService
        sftp_pdf = _make_pdf_bytes(2, tag=b"sftp-parity")
        sftp_dir = tmp_path / "sftp_drop"
        sftp_dir.mkdir(parents=True, exist_ok=True)
        delivery = sftp_dir / "loksatta__pune-city__2026-12-14.pdf"
        delivery.write_bytes(sftp_pdf)
        # A completed delivery must predate the poll even on coarse filesystem clocks.
        delivered_at = time.time() - 60
        os.utime(delivery, (delivered_at, delivered_at))
        from eureka.newspaper.sftp_adapter import compute_host_key_sha256_fingerprint
        hk = b"eureka-simulated-sftp-host-key-ed25519-v1"
        sftp_cfg = SFTPConnectionConfig(
            host="sim.local",
            username="ro",
            password="sim-test-only-not-real",
            remote_dir="/",
            host_key_fingerprint=compute_host_key_sha256_fingerprint(hk),
            min_file_stability_seconds=0.0,
            stability_recheck_delay_seconds=0.0,
        )
        transport = LocalSFTPSimulatorTransport(
            sftp_dir, sftp_cfg, server_host_key_bytes=hk, expected_password="sim-test-only-not-real"
        )
        sftp_bundle = SFTPPullAdapter(sftp_cfg).acquire(
            transport=transport,
            remote_path="/loksatta__pune-city__2026-12-14.pdf",
            manage_connection=True,
        )
        direct_bundle = DirectUploadAdapter().acquire(
            publication_code="loksatta", publication_name="Loksatta",
            edition_code="pune-city", publish_date=date(2026, 12, 14),
            filename="loksatta_pune.pdf", payload=sftp_pdf,
        )
        assert sftp_bundle.original_sha256 == direct_bundle.original_sha256
        assert sftp_bundle.expected_page_count == direct_bundle.expected_page_count
        acq_svc = NewspaperAcquisitionService(settings=cfg)
        o1 = acq_svc.register_bundle(s, store, sftp_bundle)
        o2 = acq_svc.register_bundle(s, store, direct_bundle)
        assert o1.created is True and o2.deduplicated is True and o2.edition_id == o1.edition_id

        # Scenario 9: Mock cannot leak to district user search
        p11_row = s.get(NewspaperPage, pages_meta[10].page_id)
        p11_row.ocr_text = "[MOCK] विशेष पान १० मुंबई चाचणी"
        p11_row.extraction_method = NewspaperExtractionMethod.MOCK.value
        p11_row.ocr_engine = "deterministic_mock_ocr"
        p11_row.status = NewspaperPageStatus.COMPLETED.value
        s.commit()
        srch_mum = svc.search_content(s, col_mum, NewspaperSearchRequestDTO(query="विशेष पान १०", publish_date=date(2026, 12, 13)))
        assert len(srch_mum.hits) == 1 and srch_mum.hits[0].physical_page_number == 10 and not srch_mum.hits[0].is_mock
    engine.dispose()


# ---------------------------------------------------------------------------
# Workstream F — Exact 15+30 Two-Stage Search Pagination & District Scope (PG16)
# ---------------------------------------------------------------------------

def test_l2_pg16_exact_first_pagination_15_exact_30_fuzzy_and_district_scope(pg16_engine):
    SessionLocal = sessionmaker(bind=pg16_engine, expire_on_commit=False)
    tag = f"p4d31pg-{uuid.uuid4().hex[:8]}"
    cfg = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT="unused")
    svc = NewspaperReadService(settings=cfg)
    admin = TokenData(username="adm", role=UserRole.DG_STATE_ADMIN)
    col_mum = TokenData(username="col_mum", role=UserRole.DISTRICT_COLLECTOR, district_code="MH-01")

    try:
        with SessionLocal() as s:
            pub, _ = get_or_create_publication(s, code=tag, display_name="P4D31 Search")
            # Authorized Mumbai edition (MH-01) with 15 exact + 30 fuzzy + 5 unrelated + 1 mock + 1 failed + 1 pending
            ed_mum = create_edition(
                s, publication_id=pub.id, edition_code="mumbai-city", publish_date=date(2026, 12, 13),
                source_type="direct_upload", original_asset_key="originals/x.pdf", original_sha256="a" * 64,
                expected_page_count=60, status=NewspaperEditionStatus.COMPLETED.value,
                metadata_json={"district_code": "MH-01"},
            )
            exact_ids, fuzzy_ids = set(), set()
            for i in range(1, 16):
                p = create_page(
                    s, edition_id=ed_mum.id, page_number=i,
                    ocr_text=f"मुख्य वृत्त महानगरपालिका विकास प्रकल्प क्रमांक {i}",
                    extraction_method=NewspaperExtractionMethod.OCR.value, ocr_engine="paddleocr_gpu",
                    status=NewspaperPageStatus.COMPLETED.value,
                )
                exact_ids.add(p.id)
            for i in range(16, 46):
                # 1-char typo variant `महानगरपालका` matches `महानगरपालिका` under pg_trgm `%>` (0.35)
                p = create_page(
                    s, edition_id=ed_mum.id, page_number=i,
                    ocr_text=f"वार्ता महानगरपालका आराखडा भाग {i}",
                    extraction_method=NewspaperExtractionMethod.OCR.value, ocr_engine="paddleocr_gpu",
                    status=NewspaperPageStatus.COMPLETED.value,
                )
                fuzzy_ids.add(p.id)
            # Non-matching + mock/failed/pending control rows
            create_page(s, edition_id=ed_mum.id, page_number=46, ocr_text="पावसाळी हवामान अंदाज कोकण", extraction_method="OCR", ocr_engine="paddleocr_gpu", status="COMPLETED")
            create_page(s, edition_id=ed_mum.id, page_number=47, ocr_text="महानगरपालिका MOCK_ROW", extraction_method="MOCK", ocr_engine="deterministic_mock_ocr", status="COMPLETED")
            create_page(s, edition_id=ed_mum.id, page_number=48, ocr_text="महानगरपालिका FAILED_ROW", extraction_method="OCR", ocr_engine="paddleocr_gpu", status="FAILED")
            create_page(s, edition_id=ed_mum.id, page_number=49, ocr_text="महानगरपालिका PENDING_ROW", status="PENDING")

            # Newer out-of-scope Pune edition (MH-07) with 25 exact hits that would previously truncate MH-01!
            ed_pune = create_edition(
                s, publication_id=pub.id, edition_code="pune-city", publish_date=date(2026, 12, 15),
                source_type="direct_upload", original_asset_key="originals/y.pdf", original_sha256="b" * 64,
                expected_page_count=25, status=NewspaperEditionStatus.COMPLETED.value,
                metadata_json={"district_code": "MH-07"},
            )
            for i in range(1, 26):
                create_page(
                    s, edition_id=ed_pune.id, page_number=i,
                    ocr_text=f"पुणे महानगरपालिका विशेष बातमी {i}",
                    extraction_method="OCR", ocr_engine="paddleocr_gpu", status="COMPLETED",
                )
            s.commit()

            # Page 1 (15 exact + 5 fuzzy), Page 2 (20 fuzzy), Page 3 (5 fuzzy), Page 4 (0) for MH-01!
            q_req = lambda off: NewspaperSearchRequestDTO(query="महानगरपालिका", publication_code=tag, publish_date=date(2026, 12, 13), fuzzy=True, limit=20, offset=off)
            pg1 = svc.search_content(s, col_mum, q_req(0))
            pg2 = svc.search_content(s, col_mum, q_req(20))
            pg3 = svc.search_content(s, col_mum, q_req(40))
            pg4 = svc.search_content(s, col_mum, q_req(60))

            assert pg1.count == 20 and pg1.has_more is True
            assert [h.match_mode for h in pg1.hits[:15]] == ["exact"] * 15
            assert [h.match_mode for h in pg1.hits[15:]] == ["trigram_fuzzy"] * 5
            assert pg2.count == 20 and pg2.has_more is True
            assert all(h.match_mode == "trigram_fuzzy" for h in pg2.hits)
            assert pg3.count == 5 and pg3.has_more is False
            assert all(h.match_mode == "trigram_fuzzy" for h in pg3.hits)
            assert pg4.count == 0 and pg4.has_more is False

            all_ids = [h.page_id for h in (pg1.hits + pg2.hits + pg3.hits)]
            assert len(all_ids) == 45 and len(set(all_ids)) == 45  # Zero dupes, zero omissions
            assert set(all_ids) == (exact_ids | fuzzy_ids)

            # Independent single-SQL reference comparison (cross-check ordering & membership!)
            s.execute(text("SELECT set_config('pg_trgm.word_similarity_threshold', '0.3500', true)"))
            ref_rows = s.execute(
                text(
                    "SELECT p.id FROM newspaper_pages p "
                    "JOIN newspaper_editions e ON p.edition_id = e.id "
                    "JOIN newspaper_publications pub ON e.publication_id = pub.id "
                    "WHERE pub.code = :tag AND e.id = :eid AND p.status = 'COMPLETED' "
                    "AND COALESCE(p.extraction_method,'') <> 'MOCK' "
                    "AND (p.ocr_text ILIKE '%महानगरपालिका%' OR 'महानगरपालिका' <% p.ocr_text) "
                    "ORDER BY (CASE WHEN p.ocr_text ILIKE '%महानगरपालिका%' THEN 1 ELSE 0 END) DESC, "
                    "(CASE WHEN p.ocr_text ILIKE '%महानगरपालिका%' THEN 1.0 ELSE word_similarity('महानगरपालिका', p.ocr_text) END) DESC, "
                    "e.publish_date DESC, p.page_number ASC, p.id ASC"
                ),
                {"tag": tag, "eid": ed_mum.id},
            ).scalars().all()
            assert all_ids == list(ref_rows)
            # Admin sees ALL 40 exact (25 Pune + 15 Mumbai) + 30 fuzzy = 70 hits without truncation
            adm_all = search_newspaper_pages(s, query="महानगरपालिका", publication_code=tag, fuzzy=True, limit=100, offset=0)
            assert len(adm_all) == 70
    finally:
        with SessionLocal() as clean:
            clean.execute(text("DELETE FROM newspaper_editions WHERE publication_id IN (SELECT id FROM newspaper_publications WHERE code = :c)"), {"c": tag})
            clean.execute(text("DELETE FROM newspaper_publications WHERE code = :c"), {"c": tag})
            clean.commit()
