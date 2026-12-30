"""Phase 4D.3 Newspaper backend hardening, authorization, API contracts, storage & recovery tests."""

from __future__ import annotations

import errno
import io
import secrets
import threading
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from eureka.api.auth import TokenData
from eureka.core.config import Settings
from eureka.models.base import Base
from eureka.models.enums import UserRole
from eureka.newspaper.api_contracts import (
    NewspaperSearchRequestDTO,
    NewspaperUploadRequestDTO,
)
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError
from eureka.newspaper.authorization import (
    NewspaperAuthenticationRequiredError,
    NewspaperAuthorizationError,
    NewspaperOperation,
    adapt_principal,
    authorize_operation,
    can_include_mock,
    can_view_internal_diagnostics,
    describe_authorization_matrix,
    is_edition_in_principal_scope,
    sanitize_error_detail,
)
from eureka.newspaper.enums import (
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperOutboxStatus,
    NewspaperPageStatus,
)
from eureka.newspaper.models import (
    NewspaperEdition,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
)
from eureka.newspaper.ocr.base import NonRetryableOCRError, OCRPageResult, RetryableOCRError
from eureka.newspaper.ocr.mock import DeterministicMockOCREngine
from eureka.newspaper.processing import (
    NewspaperOutboxDispatcher,
    NewspaperPageProcessor,
    recover_expired_leases_and_dispatches,
    rerun_failed_page,
)
from eureka.newspaper.rendering import RenderedPageAsset
from eureka.newspaper.repositories import create_edition, create_page, enqueue_outbox_job, get_or_create_publication
from eureka.newspaper.storage import (
    InvalidAssetKeyError,
    LocalNewspaperStorage,
    NewspaperStorageError,
    StorageSpaceExhaustedError,
    build_original_asset_key,
    build_page_image_key,
    compute_sha256_bytes,
    estimate_storage_capacity,
    inspect_storage_usage,
)
from eureka.newspaper.tasks import validate_worker_startup_configuration
from eureka.newspaper.validators import PackageValidationError, validate_zip_package

from test_newspaper_phase4d2_reliability import pg16_engine
MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)
MINIMAL_PDF = (
    b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
    b"2 0 obj<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>endobj\n"
    b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>endobj\n"
    b"4 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>endobj\n"
    b"xref\n0 5\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n"
    b"0000000120 00000 n \n0000000188 00000 n \ntrailer<< /Size 5 /Root 1 0 R >>\n"
    b"startxref\n256\n%%EOF\n"
)


def _make_sqlite_session():
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(
        engine,
        tables=[
            NewspaperPublication.__table__,
            NewspaperEdition.__table__,
            NewspaperPage.__table__,
            NewspaperJobOutbox.__table__,
        ],
    )
    return sessionmaker(bind=engine, expire_on_commit=False), engine


def _seed_sample_data(session, storage: LocalNewspaperStorage):
    pub, _ = get_or_create_publication(session, code="lokmat", display_name="लोकमत")
    pdf_sha = compute_sha256_bytes(MINIMAL_PDF)
    png_sha = compute_sha256_bytes(MINIMAL_PNG)

    orig_mum = build_original_asset_key(
        publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai-city", sha256_hex=pdf_sha
    )
    storage.store_bytes(orig_mum, MINIMAL_PDF, expected_sha256=pdf_sha, content_type="application/pdf")
    img_mum = build_page_image_key(
        publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai-city", page_number=1
    )
    storage.store_bytes(img_mum, MINIMAL_PNG, expected_sha256=png_sha, content_type="image/png")

    ed_mum = create_edition(
        session,
        publication_id=pub.id,
        edition_code="mumbai-city",
        publish_date=date(2026, 12, 13),
        source_type="direct_upload",
        original_asset_key=orig_mum,
        original_sha256=pdf_sha,
        expected_page_count=3,
        status=NewspaperEditionStatus.PARTIAL_FAILURE.value,
        metadata_json={"district_code": "mumbai", "page_metadata": {"1": {"printed_page_number": "A1"}}},
    )
    p1_ok = create_page(
        session,
        edition_id=ed_mum.id,
        page_number=1,
        rendered_image_key=img_mum,
        rendered_image_sha256=png_sha,
        ocr_text="मुंबई महानगरपालिका प्रसिद्ध विकास योजना २०२६",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        ocr_model_version="PP-OCRv5_mobile_det+devanagari_PP-OCRv5_mobile_rec@mr:po3.4.1:mc10000",
        confidence=0.95,
        status=NewspaperPageStatus.COMPLETED.value,
    )
    p2_fail_with_img = create_page(
        session,
        edition_id=ed_mum.id,
        page_number=2,
        rendered_image_key=img_mum,
        rendered_image_sha256=png_sha,
        status=NewspaperPageStatus.FAILED.value,
    )
    p2_fail_with_img.last_error = "OCR failed at /var/eureka/private/secret.json"
    p3_mock = create_page(
        session,
        edition_id=ed_mum.id,
        page_number=3,
        ocr_text="[MOCK] मुंबई चाचणी मजकूर",
        extraction_method=NewspaperExtractionMethod.MOCK.value,
        ocr_engine="deterministic_mock_ocr",
        status=NewspaperPageStatus.COMPLETED.value,
    )

    ed_pune = create_edition(
        session,
        publication_id=pub.id,
        edition_code="pune-city",
        publish_date=date(2026, 12, 13),
        source_type="direct_upload",
        original_asset_key=orig_mum,
        original_sha256=pdf_sha,
        expected_page_count=1,
        status=NewspaperEditionStatus.COMPLETED.value,
        metadata_json={"district_code": "pune"},
    )
    p_pune = create_page(
        session,
        edition_id=ed_pune.id,
        page_number=1,
        ocr_text="पुणे महानगरपालिका पाणीपुरवठा योजना २०२६",
        extraction_method=NewspaperExtractionMethod.OCR.value,
        ocr_engine="paddleocr_gpu",
        status=NewspaperPageStatus.COMPLETED.value,
    )
    session.commit()
    return ed_mum, p1_ok, p2_fail_with_img, p3_mock, ed_pune, p_pune


# ---------------------------------------------------------------------------
# Workstream B — Newspaper Authorization Policy (Synthetic Principals Only)
# ---------------------------------------------------------------------------

def test_l1_authorization_matrix_and_synthetic_principals():
    admin = TokenData(username="admin_syn", role=UserRole.DG_STATE_ADMIN, district_code=None)
    collector_mum = TokenData(username="col_mum", role=UserRole.DISTRICT_COLLECTOR, district_code="mumbai")
    dio_pune = TokenData(username="dio_pune", role=UserRole.DIO_DESK, district_code="pune")
    dio_no_dist = TokenData(username="dio_blank", role=UserRole.DIO_DESK, district_code=None)

    # Missing / unsupported principals fail closed
    with pytest.raises(NewspaperAuthenticationRequiredError):
        adapt_principal(None)
    with pytest.raises(NewspaperAuthorizationError):
        adapt_principal(type("Fake", (), {"username": "x", "role": "SUPER_HACKER", "district_code": None})())

    # Admin allowed all operations including include_mock & diagnostics
    for op in NewspaperOperation:
        assert authorize_operation(admin, op).is_state_admin
    assert can_include_mock(admin) is True
    assert can_view_internal_diagnostics(admin) is True

    # District roles denied write/retry/admin and include_mock
    for actor in (collector_mum, dio_pune):
        assert authorize_operation(actor, NewspaperOperation.SEARCH_CONTENT).username == actor.username
        assert can_include_mock(actor) is False
        assert can_view_internal_diagnostics(actor) is False
        for denied_op in (
            NewspaperOperation.UPLOAD_EDITION,
            NewspaperOperation.RETRY_FAILED_PAGE,
            NewspaperOperation.ADMIN_INGESTION,
        ):
            with pytest.raises(NewspaperAuthorizationError):
                authorize_operation(actor, denied_op)

    # Scope enforcement
    assert is_edition_in_principal_scope(collector_mum, edition_code="mumbai-city", metadata_json={}) is True
    assert is_edition_in_principal_scope(collector_mum, edition_code="pune-city", metadata_json={}) is False
    assert is_edition_in_principal_scope(dio_no_dist, edition_code="mumbai-city", metadata_json={}) is False

    matrix = describe_authorization_matrix()
    assert UserRole.DISTRICT_COLLECTOR.value in matrix["pending_business_approval"]
    assert "[path]" in sanitize_error_detail("Failed reading /var/eureka/assets/a.pdf and C:\\secret\\x.png")


# ---------------------------------------------------------------------------
# Workstream C — Worker Isolation & Startup Configuration Matrix
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "kwargs,expected_canon,expected_err_code",
    [
        ({"NEWSPAPER_PIPELINE_ENABLED": False, "NEWSPAPER_OCR_ENGINE": "mock", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu"}, "mock", None),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "mock", "ENVIRONMENT": "development", "NEWSPAPER_WORKER_ROLE": "non_gpu"}, "mock", None),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "mock", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu"}, None, "WORKER_MOCK_FORBIDDEN_IN_PRODUCTION"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "paddleocr_gpu", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "gpu"}, "paddleocr_gpu", None),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "paddleocr_gpu", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu"}, None, "WORKER_ROLE_ENGINE_MISMATCH"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "mock", "ENVIRONMENT": "development", "NEWSPAPER_WORKER_ROLE": "gpu"}, None, "WORKER_ROLE_ENGINE_MISMATCH"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "document_ai", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "gpu", "NEWSPAPER_OCR_EXTERNAL_ENABLED": True}, None, "WORKER_ROLE_ENGINE_MISMATCH"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "document_ai", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_OCR_EXTERNAL_ENABLED": False}, None, "EXTERNAL_OCR_DISABLED"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "document_ai", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu", "NEWSPAPER_OCR_EXTERNAL_ENABLED": True}, "document_ai", None),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "unknown_xyz", "ENVIRONMENT": "production", "NEWSPAPER_WORKER_ROLE": "non_gpu"}, None, "UNSUPPORTED_OCR_ENGINE"),
        ({"NEWSPAPER_PIPELINE_ENABLED": True, "NEWSPAPER_OCR_ENGINE": "mock", "ENVIRONMENT": "development", "NEWSPAPER_WORKER_ROLE": "hybrid"}, None, "WORKER_ROLE_INVALID"),
    ],
)
def test_l1_worker_configuration_matrix(kwargs, expected_canon, expected_err_code):
    cfg = Settings(JWT_SECRET_KEY=secrets.token_hex(32), **kwargs)
    if expected_err_code is not None:
        with pytest.raises(NonRetryableOCRError) as exc_info:
            validate_worker_startup_configuration(cfg)
        assert exc_info.value.error_code == expected_err_code
    else:
        assert validate_worker_startup_configuration(cfg) == expected_canon


# ---------------------------------------------------------------------------
# Workstream D — API Contracts & Service Readiness (No HTTP Routes Registered)
# ---------------------------------------------------------------------------

def test_l1_api_service_contracts_auth_and_sanitization(tmp_path: Path):
    SessionLocal, engine = _make_sqlite_session()
    storage = LocalNewspaperStorage(tmp_path / "store")
    cfg_on = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(tmp_path / "store"))
    cfg_off = Settings(NEWSPAPER_PIPELINE_ENABLED=False, NEWSPAPER_STORAGE_ROOT=str(tmp_path / "store"))
    svc = NewspaperReadService(settings=cfg_on)
    svc_off = NewspaperReadService(settings=cfg_off)

    admin = TokenData(username="admin_syn", role=UserRole.DG_STATE_ADMIN)
    col_mum = TokenData(username="col_mum", role=UserRole.DISTRICT_COLLECTOR, district_code="mumbai")

    with SessionLocal() as session:
        ed_mum, p1_ok, p2_fail, p3_mock, ed_pune, p_pune = _seed_sample_data(session, storage)

        # Feature disabled fails cleanly with 503
        with pytest.raises(NewspaperServiceError) as exc_dis:
            svc_off.list_publications(session, admin)
        assert exc_dis.value.error_code == "FEATURE_DISABLED" and exc_dis.value.http_status == 503

        # Unauthenticated rejected with 401
        with pytest.raises(NewspaperServiceError) as exc_u:
            svc.list_publications(session, None)
        assert exc_u.value.http_status == 401

        # District scoping hides Pune from Mumbai collector
        eds_mum = svc.list_editions(session, col_mum)
        assert [e.edition_code for e in eds_mum] == ["mumbai-city"]
        with pytest.raises(NewspaperServiceError) as exc_scope:
            svc.get_edition_detail(session, col_mum, ed_pune.id)
        assert exc_scope.value.http_status == 403

        # Cross-edition page mismatch rejected
        with pytest.raises(NewspaperServiceError) as exc_mismatch:
            svc.get_page_metadata(session, admin, ed_mum.id, p_pune.id)
        assert exc_mismatch.value.http_status == 403

        # Printed page number comes strictly from metadata (never fabricated)
        p1_meta = svc.get_page_metadata(session, col_mum, ed_mum.id, p1_ok.id)
        assert p1_meta.physical_page_number == 1
        assert p1_meta.printed_page_number == "A1"
        assert p1_meta.accuracy_verified is False
        dumped = p1_meta.model_dump()
        for forbidden in ("rendered_image_key", "original_asset_key", "worker_id", "claim_token", "payload"):
            assert forbidden not in dumped

        # Failed OCR with available image: image retrievable, OCR text unavailable, error sanitized
        img_dto = svc.get_page_image(session, storage, col_mum, ed_mum.id, p2_fail.id)
        assert img_dto.content == MINIMAL_PNG and img_dto.content_type == "image/png"
        txt_fail = svc.get_page_text(session, col_mum, ed_mum.id, p2_fail.id)
        assert txt_fail.image_available is True and txt_fail.ocr_text_available is False
        assert "/var/eureka" not in (txt_fail.error_summary or "")

        # Ordinary user denied include_mock; admin can opt in and sees is_mock=True
        with pytest.raises(NewspaperServiceError) as exc_mock:
            svc.search_content(session, col_mum, NewspaperSearchRequestDTO(query="मुंबई", publish_date=date(2026, 12, 13), include_mock=True))
        assert exc_mock.value.http_status == 403
        res_col = svc.search_content(session, col_mum, NewspaperSearchRequestDTO(query="मुंबई", publish_date=date(2026, 12, 13)))
        assert len(res_col.hits) == 1 and res_col.hits[0].edition_code == "mumbai-city"
        res_adm = svc.search_content(session, admin, NewspaperSearchRequestDTO(query="मुंबई", publish_date=date(2026, 12, 13), include_mock=True))
        assert any(h.is_mock for h in res_adm.hits)

        # Collector denied retry & upload; admin succeeds retrying failed page without reacquisition
        with pytest.raises(NewspaperServiceError) as exc_retry_deny:
            svc.retry_failed_page(session, col_mum, ed_mum.id, p2_fail.id)
        assert exc_retry_deny.value.http_status == 403
        with pytest.raises(NewspaperServiceError) as exc_up_deny:
            svc.upload_edition(
                session, storage, col_mum,
                NewspaperUploadRequestDTO(
                    publication_code="lokmat", publication_name="लोकमत", edition_code="nashik-city",
                    publish_date=date(2026, 12, 14), filename="test.pdf", payload=MINIMAL_PDF,
                ),
            )
        assert exc_up_deny.value.http_status == 403

        retry_res = svc.retry_failed_page(session, admin, ed_mum.id, p2_fail.id)
        assert retry_res.requeued is True and retry_res.page_status == NewspaperPageStatus.RETRY_ELIGIBLE.value
        status_dto = svc.get_processing_status(session, admin, ed_mum.id)
        assert status_dto.mock_pages == 1 and status_dto.images_ready_pages == 2

        # Direct upload duplicate & conflict handling
        up_req = NewspaperUploadRequestDTO(
            publication_code="lokmat", publication_name="लोकमत", edition_code="thane-city",
            publish_date=date(2026, 12, 14), filename="ed.pdf", payload=MINIMAL_PDF,
        )
        up1 = svc.upload_edition(session, storage, admin, up_req)
        up2 = svc.upload_edition(session, storage, admin, up_req)
        assert up1.created is True and up2.deduplicated is True and up2.jobs_enqueued == 0
        with pytest.raises(NewspaperServiceError) as exc_conflict:
            svc.upload_edition(
                session, storage, admin,
                up_req.model_copy(update={"payload": MINIMAL_PDF + b"\n%diff\n"}),
            )
        assert exc_conflict.value.http_status == 409

    engine.dispose()


# ---------------------------------------------------------------------------
# Workstream E — Storage Safeguards, Magic Headers & Capacity Projections
# ---------------------------------------------------------------------------

def test_l1_storage_safeguards_enospc_magic_and_capacity(tmp_path: Path):
    storage = LocalNewspaperStorage(tmp_path / "store")
    k1 = build_page_image_key(publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai", page_number=1)
    storage.store_bytes(k1, MINIMAL_PNG, content_type="image/png")
    orphan = build_page_image_key(publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai", page_number=2)
    storage.store_bytes(orphan, MINIMAL_PNG, content_type="image/png")

    # ENOSPC mapped to StorageSpaceExhaustedError without leaking host path
    k_full = build_page_image_key(publication_code="lokmat", publish_date=date(2026, 12, 13), edition_code="mumbai", page_number=3)
    with patch("builtins.open", side_effect=OSError(errno.ENOSPC, f"No space left on {tmp_path}")):
        with pytest.raises(StorageSpaceExhaustedError) as exc_sp:
            storage.store_bytes(k_full, MINIMAL_PNG)
        assert str(tmp_path) not in str(exc_sp.value)

    # Read-only orphan report never deletes anything
    report = inspect_storage_usage(storage, referenced_keys={k1, "pages/lokmat/2026/12/13/mumbai/missing.png"})
    assert report.orphan_keys == (orphan,)
    assert "pages/lokmat/2026/12/13/mumbai/missing.png" in report.missing_referenced_keys
    assert storage.exists(orphan) is True

    # ZIP fake-PNG rejected by magic header check
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("page_01.png", b"NOT_REALLY_A_PNG_EXECUTABLE")
    with pytest.raises(PackageValidationError, match="not a valid PNG"):
        validate_zip_package(buf.getvalue())

    # Symlink component check inside storage root (mocked to stay portable without Windows symlink privs)
    with patch.object(Path, "is_symlink", return_value=True):
        with pytest.raises(InvalidAssetKeyError, match="Symlink component rejected"):
            storage.resolve_path(k1)

    # Capacity estimate uses Phase 4D.2 measured ratios
    cap = estimate_storage_capacity(pages_per_day=56, retention_days_list=(30, 90, 365))
    assert cap["projections"]["30_days"]["total_pages"] == 1680
    assert cap["projections"]["90_days"]["total_pages"] == 5040
    assert cap["projections"]["365_days"]["total_pages"] == 20440


# ---------------------------------------------------------------------------
# Workstream G — Targeted Failure, Recovery & Live PG16/Redis Smoke
# ---------------------------------------------------------------------------

def test_l2_pg16_crash_after_render_retry_and_stale_worker(pg16_engine, tmp_path: Path):
    SessionLocal = sessionmaker(bind=pg16_engine, expire_on_commit=False)
    storage = LocalNewspaperStorage(tmp_path / "pg_store")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(tmp_path / "pg_store"),
        NEWSPAPER_OCR_LEASE_SECONDS=120,
        NEWSPAPER_OCR_MAX_ATTEMPTS=2,
        NEWSPAPER_OCR_RETRY_BASE_SECONDS=0,
    )
    proc = NewspaperPageProcessor()
    tag = f"p4d3rec-{uuid.uuid4().hex[:8]}"

    class _FakeRenderer:
        def __init__(self):
            self.calls = 0

        def ensure_page_rendered(self, store, req):
            self.calls += 1
            key = build_page_image_key(
                publication_code=req.publication_code, publish_date=req.publish_date,
                edition_code=req.edition_code, page_number=req.page_number,
            )
            rec = store.store_bytes(key, MINIMAL_PNG, content_type="image/png")
            return req, RenderedPageAsset(
                asset_key=rec.asset_key,
                sha256=rec.sha256,
                size_bytes=rec.size_bytes,
                width_px=1,
                height_px=1,
                dpi=300,
                effective_dpi=300.0,
                page_number=req.page_number,
                page_count=2,
                reused_existing=False,
                downscaled=False,
                renderer_name="fake",
                renderer_version="1.0",
            )

    class _FailOnceOCR:
        def __init__(self):
            self.calls = 0
        engine_name = "test_ocr"
        engine_version = "v1"

        def process_page(self, req, **_kw):
            self.calls += 1
            raise RetryableOCRError("Simulated crash after render", error_code="SIM_CRASH")

    try:
        with SessionLocal() as s:
            pub, _ = get_or_create_publication(s, code=tag, display_name="P4D3 Test")
            sha = compute_sha256_bytes(MINIMAL_PDF)
            orig_key = build_original_asset_key(publication_code=tag, publish_date=date(2026, 12, 13), edition_code="mumbai-city", sha256_hex=sha)
            storage.store_bytes(orig_key, MINIMAL_PDF, expected_sha256=sha, content_type="application/pdf")
            ed = create_edition(
                s, publication_id=pub.id, edition_code="mumbai-city", publish_date=date(2026, 12, 13),
                source_type="direct_upload", original_asset_key=orig_key, original_sha256=sha, expected_page_count=2,
            )
            p1 = create_page(s, edition_id=ed.id, page_number=1)
            p2 = create_page(s, edition_id=ed.id, page_number=2)
            j1 = enqueue_outbox_job(s, edition_id=ed.id, page_id=p1.id)
            j2 = enqueue_outbox_job(s, edition_id=ed.id, page_id=p2.id)
            s.commit()
            ed_id, p1_id, p2_id, j1_id, j2_id = ed.id, p1.id, p2.id, j1.id, j2.id

        # Worker A claims p1, persists rendered PNG, then "crashes" (lease expires)
        with SessionLocal() as s:
            req1, tok_stale, early = proc.claim_page(s, page_id=p1_id, worker_id="w_stale", job_id=j1_id, settings=cfg)
            assert early is None and req1 is not None and tok_stale is not None
            fake_r = _FakeRenderer()
            _, asset = fake_r.ensure_page_rendered(storage, req1)
            assert proc.persist_rendered_image(s, page_id=p1_id, claim_token=tok_stale, asset=asset) is True
            # Force lease expiry to simulate crash before OCR persistence
            p_row = s.get(NewspaperPage, p1_id)
            p_row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            s.commit()
            saved_img_key = asset.asset_key

        # Recovery sweep re-arms p1 while keeping rendered image intact
        with SessionLocal() as s:
            rec_sum = recover_expired_leases_and_dispatches(s, settings=cfg)
            assert rec_sum.expired_leases_requeued >= 1
            p_row = s.get(NewspaperPage, p1_id)
            assert p_row.rendered_image_key == saved_img_key
            assert p_row.status == NewspaperPageStatus.RETRY_ELIGIBLE.value
            s.commit()

        # Worker B claims p1 and completes successfully using existing image
        with SessionLocal() as s:
            req1b, tok_new, early = proc.claim_page(s, page_id=p1_id, worker_id="w_new", job_id=j1_id, settings=cfg)
            assert req1b is not None and tok_new is not None and tok_new != tok_stale
            res_ok = OCRPageResult(
                extracted_text="मुंबई चाचणी यशस्वी", extraction_method=NewspaperExtractionMethod.OCR.value,
                engine_name="test_ocr", engine_version="v1", confidence=0.98,
            )
            out_ok = proc.persist_success(s, page_id=p1_id, edition_id=ed_id, claim_token=tok_new, result=res_ok, job_id=j1_id)
            assert out_ok.outcome == "completed"
            # Stale Worker A wakes up and attempts to overwrite accepted result -> rejected
            stale_out = proc.persist_success(s, page_id=p1_id, edition_id=ed_id, claim_token=tok_stale, result=res_ok, job_id=j1_id)
            assert stale_out.outcome == "stale_claim"
            s.commit()

        # Worker C fails p2 after rendering; p1 unaffected; rerun_failed_page resets p2 without reacquisition
        with SessionLocal() as s:
            req2, tok2, _ = proc.claim_page(s, page_id=p2_id, worker_id="w_p2", job_id=j2_id, settings=cfg)
            _, asset2 = _FakeRenderer().ensure_page_rendered(storage, req2)
            assert proc.persist_rendered_image(s, page_id=p2_id, claim_token=tok2, asset=asset2) is True
            fail_out = proc.persist_failure(
                s, page_id=p2_id, edition_id=ed_id, claim_token=tok2,
                attempt_number=cfg.NEWSPAPER_OCR_MAX_ATTEMPTS,
                error=RuntimeError("exhausted"), job_id=j2_id, settings=cfg,
            )
            assert fail_out.outcome == "failed"
            s.commit()

        with SessionLocal() as s:
            ed_row = s.get(NewspaperEdition, ed_id)
            assert ed_row.status == NewspaperEditionStatus.PARTIAL_FAILURE.value
            rerun_failed_page(s, page_id=p2_id, settings=cfg)
            s.commit()
            p1_final = s.get(NewspaperPage, p1_id)
            p2_after = s.get(NewspaperPage, p2_id)
            assert p1_final.status == NewspaperPageStatus.COMPLETED.value
            assert p1_final.rendered_image_key == saved_img_key
            assert p2_after.status == NewspaperPageStatus.RETRY_ELIGIBLE.value
            assert p2_after.rendered_image_key == asset2.asset_key
    finally:
        with SessionLocal() as clean:
            clean.execute(text("DELETE FROM newspaper_editions WHERE publication_id IN (SELECT id FROM newspaper_publications WHERE code = :c)"), {"c": tag})
            clean.execute(text("DELETE FROM newspaper_publications WHERE code = :c"), {"c": tag})
            clean.commit()


def test_l3_live_redis_celery_non_eager_mock_roundtrip(pg16_engine, tmp_path: Path):
    """Verify isolated Redis (6389) + non-eager Newspaper outbox publish & mock-engine execution."""
    import redis

    r = redis.Redis(host="127.0.0.1", port=6389, db=0, socket_connect_timeout=2)
    try:
        r.ping()
    except Exception:
        pytest.skip("Isolated Redis on port 6389 not available")

    r.flushdb()
    SessionLocal = sessionmaker(bind=pg16_engine, expire_on_commit=False)
    storage = LocalNewspaperStorage(tmp_path / "l3_store")
    cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(tmp_path / "l3_store"),
        NEWSPAPER_OCR_ENGINE="mock",
        ENVIRONMENT="development",
    )
    tag = f"p4d3l3-{uuid.uuid4().hex[:8]}"
    try:
        with SessionLocal() as s:
            pub, _ = get_or_create_publication(s, code=tag, display_name="P4D3 L3")
            sha = compute_sha256_bytes(MINIMAL_PDF)
            orig_key = build_original_asset_key(publication_code=tag, publish_date=date(2026, 12, 13), edition_code="mumbai-city", sha256_hex=sha)
            storage.store_bytes(orig_key, MINIMAL_PDF, expected_sha256=sha, content_type="application/pdf")
            ed = create_edition(
                s, publication_id=pub.id, edition_code="mumbai-city", publish_date=date(2026, 12, 13),
                source_type="direct_upload", original_asset_key=orig_key, original_sha256=sha, expected_page_count=1,
            )
            p1 = create_page(s, edition_id=ed.id, page_number=1)
            j1 = enqueue_outbox_job(s, edition_id=ed.id, page_id=p1.id)
            s.commit()
            ed_id, p1_id, j1_id = ed.id, p1.id, j1.id

        # Real Redis publish via isolated Kombu queue push (never touches default Redis 6379)
        published_ids = []
        def _redis_publisher(job, task_id: str) -> str:
            r.rpush("newspaper_ocr", f"{job.id}:{job.page_id}:{task_id}")
            published_ids.append(task_id)
            return task_id

        with SessionLocal() as s:
            summary = NewspaperOutboxDispatcher().dispatch_pending_jobs(s, publisher=_redis_publisher, settings=cfg, edition_id=ed_id)
            s.commit()
        assert summary.dispatched_jobs == 1 and len(published_ids) == 1
        assert r.llen("newspaper_ocr") == 1

        # Consume from isolated Redis and process with mock OCR; verify duplicate delivery is no-op
        raw_msg = r.lpop("newspaper_ocr").decode("utf-8")
        msg_job_id, msg_page_id, _ = raw_msg.split(":", 2)
        proc = NewspaperPageProcessor()
        with SessionLocal() as s:
            req, tok, early = proc.claim_page(s, page_id=uuid.UUID(msg_page_id), worker_id="l3_mock_w", job_id=uuid.UUID(msg_job_id), settings=cfg)
            assert early is None and req is not None and tok is not None
            ocr_res = DeterministicMockOCREngine().process_page(req)
            out = proc.persist_success(s, page_id=p1_id, edition_id=ed_id, claim_token=tok, result=ocr_res, job_id=j1_id)
            s.commit()
        assert out.outcome == "completed"

        with SessionLocal() as s:
            _, _, dup_early = proc.claim_page(s, page_id=p1_id, worker_id="l3_dup_w", job_id=j1_id, settings=cfg)
            assert dup_early is not None and dup_early.outcome == "skipped"
            p_done = s.get(NewspaperPage, p1_id)
            ed_done = s.get(NewspaperEdition, ed_id)
            assert p_done.extraction_method == NewspaperExtractionMethod.MOCK.value
            assert ed_done.status == NewspaperEditionStatus.COMPLETED.value
    finally:
        r.flushdb()
        with SessionLocal() as clean:
            clean.execute(text("DELETE FROM newspaper_editions WHERE publication_id IN (SELECT id FROM newspaper_publications WHERE code = :c)"), {"c": tag})
            clean.execute(text("DELETE FROM newspaper_publications WHERE code = :c"), {"c": tag})
            clean.commit()
