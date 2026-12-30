"""Phase 3 verification suite (Levels 1-4) for Engine-Neutral Newspaper Acquisition.

Covers:
- Level 1: EditionBundle/PageInventoryItem invariants, filename sanitization, PDF validation,
           ZIP traversal/symlink/encryption/bomb defenses, DirectUploadAdapter, feature flag,
           natural sorting, and caller SHA-256 verification.
- Level 2: Disposable PostgreSQL 16 (port 5433) integration for NewspaperAcquisitionService:
           publication/edition/page/outbox persistence, private LocalNewspaperStorage write/read,
           SHA-256 integrity, idempotent deduplication, conflicting SHA-256 rejection, and
           simulated DB failure triggering rollback + orphan cleanup.
- Level 3: End-to-end acquisition workflows (direct multi-page PDF upload & ZIP of page PNGs)
           through DirectUploadAdapter -> NewspaperAcquisitionService -> private storage + DB.
- Level 4: Isolation & licensing integrity (zero writes to Neo4j outbox_events, zero QUAD/IRF calls,
           no OCR/AGPL dependencies imported or required, no external upload endpoints added,
           default disabled feature flag, non-public storage path).
"""

from __future__ import annotations

import io
import os
import struct
import uuid
import zipfile
from datetime import date
from pathlib import Path
from typing import Tuple

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.models.orm import OutboxEvent
from eureka.newspaper import (
    AcquisitionOutcome,
    BaseNewspaperAdapter,
    ContractValidationError,
    DirectUploadAdapter,
    DuplicateEditionConflictError,
    EditionBundle,
    LocalNewspaperStorage,
    NewspaperAcquisitionService,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperJobOutbox,
    NewspaperOutboxStatus,
    NewspaperPage,
    NewspaperPageStatus,
    NewspaperPublication,
    PackageValidationError,
    PageInventoryItem,
    compute_sha256_bytes,
    inspect_and_validate_pdf_bytes,
    sanitize_upload_filename,
    validate_zip_package,
)
from eureka.newspaper.repositories import (
    NewspaperPipelineDisabledError,
    get_edition_with_pages,
)
from eureka.quad_ingestion.base import BaseIngestionAdapter

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xff\xff?"
    b"\x00\x05\xfe\x02\xfeA\x89\x18\xab\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_synthetic_pdf(page_count: int = 3, *, version: str = "1.7", encrypted: bool = False) -> bytes:
    """Create a minimal deterministic PDF byte payload with configurable /Count and trailer."""
    encrypt_marker = b" /Encrypt 99 0 R" if encrypted else b""
    leaf_objs = b"\n".join(
        f"{i + 3} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj".encode("ascii")
        for i in range(max(page_count, 1))
    )
    body = (
        f"%PDF-{version}\n"
        f"1 0 obj\n<< /Type /Catalog /Pages 2 0 R{encrypt_marker.decode('ascii')} >>\nendobj\n"
        f"2 0 obj\n<< /Type /Pages /Count {page_count} >>\nendobj\n"
    ).encode("ascii") + leaf_objs + b"\n%%EOF\n"
    return body


def _make_zip(entries: list[Tuple[str, bytes]], *, compress_type: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=compress_type) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def pg16_engine():
    """Connect strictly to disposable PostgreSQL 16 (port 5433); never SQLite or port 5432."""
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping PostgreSQL 16 Level 2-4 integration tests.")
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


# ---------------------------------------------------------------------------
# LEVEL 1: Unit, Contract, PDF Validation & ZIP Security Tests
# ---------------------------------------------------------------------------


def test_l1_contracts_and_invariants() -> None:
    pdf_bytes = _make_synthetic_pdf(page_count=2)
    sha = compute_sha256_bytes(pdf_bytes)
    items = (
        PageInventoryItem(page_number=1, filename="edition.pdf", extension=".pdf", size_bytes=len(pdf_bytes), sha256=sha),
        PageInventoryItem(page_number=2, filename="edition.pdf", extension=".pdf", size_bytes=len(pdf_bytes), sha256=sha),
    )
    bundle = EditionBundle(
        publication_code="loksatta",
        publication_name="Loksatta",
        edition_code="mumbai-main",
        publish_date=date(2026, 12, 4),
        source_type="direct_upload",
        original_filename="edition.pdf",
        original_extension=".pdf",
        original_payload=pdf_bytes,
        original_sha256=sha,
        expected_page_count=2,
        page_inventory=items,
    )
    assert bundle.expected_page_count == 2
    assert len(bundle.page_inventory) == 2

    with pytest.raises(ContractValidationError):
        EditionBundle(
            publication_code="  ",
            publication_name="Loksatta",
            edition_code="mumbai",
            publish_date=date(2026, 12, 4),
            source_type="direct_upload",
            original_filename="edition.pdf",
            original_extension=".pdf",
            original_payload=pdf_bytes,
            original_sha256=sha,
            expected_page_count=2,
            page_inventory=items,
        )

    with pytest.raises(ContractValidationError):
        EditionBundle(
            publication_code="loksatta",
            publication_name="Loksatta",
            edition_code="mumbai",
            publish_date=date(2026, 12, 4),
            source_type="direct_upload",
            original_filename="edition.pdf",
            original_extension=".pdf",
            original_payload=pdf_bytes,
            original_sha256=sha,
            expected_page_count=5,  # mismatch vs inventory length 2
            page_inventory=items,
        )


def test_l1_filename_sanitization_blocks_traversal_and_unsafe_exts() -> None:
    safe_name, ext = sanitize_upload_filename("Loksatta Mumbai (2026-12-04).PDF")
    assert ext == ".pdf"
    assert "/" not in safe_name and "\\" not in safe_name and ".." not in safe_name

    for bad_name in [
        "",
        "   ",
        "../secret.pdf",
        "dir/edition.pdf",
        "dir\\edition.pdf",
        "C:edition.pdf",
        "edition\x00.pdf",
        "script.py",
        "malware.exe",
    ]:
        with pytest.raises(PackageValidationError):
            sanitize_upload_filename(bad_name)


def test_l1_pdf_validation_rejects_malformed_truncated_encrypted_oversized() -> None:
    valid_pdf = _make_synthetic_pdf(page_count=4, version="1.7")
    summary = inspect_and_validate_pdf_bytes(valid_pdf)
    assert summary.page_count == 4
    assert summary.pdf_version == "1.7"
    assert summary.size_bytes == len(valid_pdf)
    assert summary.sha256 == compute_sha256_bytes(valid_pdf)

    # Empty
    with pytest.raises(PackageValidationError):
        inspect_and_validate_pdf_bytes(b"")

    # Missing %PDF- header
    with pytest.raises(PackageValidationError, match="header"):
        inspect_and_validate_pdf_bytes(b"NOT_A_PDF\n%%EOF\n")

    # Truncated (no %%EOF)
    with pytest.raises(PackageValidationError, match="%%EOF"):
        inspect_and_validate_pdf_bytes(b"%PDF-1.7\n1 0 obj\n<< /Type /Pages /Count 2 >>\nendobj\n")

    # Encrypted /Password protected
    with pytest.raises(PackageValidationError, match="Encrypted"):
        inspect_and_validate_pdf_bytes(_make_synthetic_pdf(page_count=2, encrypted=True))

    # Exceeds max bytes or max pages
    with pytest.raises(PackageValidationError, match="exceeds max"):
        inspect_and_validate_pdf_bytes(valid_pdf, max_bytes=16)
    with pytest.raises(PackageValidationError, match="out of valid range"):
        inspect_and_validate_pdf_bytes(valid_pdf, max_pages=2)


def test_l1_zip_security_defends_traversal_symlink_encrypted_extensions_and_bombs() -> None:
    # 1. Valid image ZIP sorts naturally: page_1, page_2, page_10 (not lexicographical page_1, page_10, page_2)
    valid_zip = _make_zip([("page_10.png", PNG_1X1), ("page_2.png", PNG_1X1), ("page_1.png", PNG_1X1)])
    summary = validate_zip_package(valid_zip)
    assert summary.entry_count == 3
    assert [e.filename for e in summary.entries] == ["page_1.png", "page_2.png", "page_10.png"]
    assert [e.page_number for e in summary.entries] == [1, 2, 3]

    # 2. Traversal / absolute / drive-colon / literal backslash entries rejected
    for unsafe_entry in ["../evil.png", "sub/../../evil.png", "/etc/passwd.png", "C:evil.png"]:
        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zi = zipfile.ZipInfo("placeholder.png")
            zi.filename = unsafe_entry
            zf.writestr(zi, PNG_1X1)
        with pytest.raises(PackageValidationError):
            validate_zip_package(bad_buf.getvalue())

    backslash_traversal_zip = _make_zip([(".._evil.png", PNG_1X1)]).replace(b".._evil.png", b"..\\evil.png")
    with pytest.raises(PackageValidationError, match="Path traversal rejected|Unsafe ZIP entry name"):
        validate_zip_package(backslash_traversal_zip)

    from eureka.newspaper.validators import _validate_zip_member_name

    with pytest.raises(PackageValidationError, match="Unsafe ZIP entry name"):
        _validate_zip_member_name("sub\\evil.png")

    # 3. Symlink ZIP entry rejected (POSIX 0o120777 << 16)
    sym_buf = io.BytesIO()
    with zipfile.ZipFile(sym_buf, "w") as zf:
        zi = zipfile.ZipInfo("page_1.png")
        zi.create_system = 3
        zi.external_attr = (0o120777 << 16)
        zf.writestr(zi, b"/etc/shadow")
    with pytest.raises(PackageValidationError, match="Symbolic link"):
        validate_zip_package(sym_buf.getvalue())

    # 4. Encrypted flag bit set in central directory rejected
    enc_buf = io.BytesIO()
    with zipfile.ZipFile(enc_buf, "w") as zf:
        zf.writestr("page_1.png", PNG_1X1)
    raw_enc = bytearray(enc_buf.getvalue())
    # Patch central directory & local header general purpose bit flag (bit 0 = encrypted) safely via ZipInfo?
    # Build manually from local + CD is brittle; test flag check directly via ZipFile Info subclass or raw header patch:
    # Local header flags at offset 6 (2 bytes little-endian): set bit 0
    raw_enc[6] |= 0x01
    cd_offset = raw_enc.index(b"PK\x01\x02")
    raw_enc[cd_offset + 8] |= 0x01
    with pytest.raises(PackageValidationError, match="Encrypted"):
        validate_zip_package(bytes(raw_enc))

    # 5. Disallowed file extension (.py / .exe)
    with pytest.raises(PackageValidationError, match="Disallowed file type"):
        validate_zip_package(_make_zip([("payload.py", b"print(1)")]))

    # 6. Mixed PDF + PNG in same archive rejected
    with pytest.raises(PackageValidationError, match="Mixed PDF and image"):
        validate_zip_package(_make_zip([("edition.pdf", _make_synthetic_pdf(1)), ("page_2.png", PNG_1X1)]))

    # 7. Decompression bomb (high compression ratio) rejected before full inflation
    compressible = b"A" * (500 * 1024)  # 500 KiB repeated bytes deflate to <2 KiB (>250x ratio)
    bomb_zip = _make_zip([("page_1.png", compressible)])
    with pytest.raises(PackageValidationError, match="compression ratio"):
        validate_zip_package(bomb_zip, max_compression_ratio=25.0)

    # 8. Uncompressed total budget exceeded rejected
    raw_store_zip = _make_zip([("page_1.png", PNG_1X1), ("page_2.png", PNG_1X1)], compress_type=zipfile.ZIP_STORED)
    with pytest.raises(PackageValidationError, match="uncompressed size"):
        validate_zip_package(raw_store_zip, max_uncompressed_bytes=100)

    # 9a. Corrupted/tampered ZIP STORED header CRC rejected deterministically as PackageValidationError
    raw_bad_crc = bytearray(_make_zip([("page_1.png", os.urandom(2048))], compress_type=zipfile.ZIP_STORED))
    cd_pos = raw_bad_crc.index(b"PK\x01\x02")
    struct.pack_into("<I", raw_bad_crc, cd_pos + 24, 10)
    struct.pack_into("<I", raw_bad_crc, 22, 10)
    with pytest.raises(PackageValidationError, match="Corrupted or unsafe ZIP entry"):
        validate_zip_package(bytes(raw_bad_crc), max_uncompressed_bytes=32 * 1024, max_compression_ratio=500.0)

    # 9b. Spoofed stream exceeding declared/remaining byte budget caught deterministically
    from unittest.mock import patch

    normal_zip = _make_zip([("page_1.png", PNG_1X1)])
    with patch.object(zipfile.ZipFile, "open", return_value=io.BytesIO(b"Z" * (64 * 1024))):
        with pytest.raises(PackageValidationError, match="exceeds safe byte budget"):
            validate_zip_package(normal_zip, max_uncompressed_bytes=32 * 1024, max_compression_ratio=5000.0)


def test_l1_direct_upload_adapter_validates_sha256_and_custom_counter() -> None:
    pdf_bytes = _make_synthetic_pdf(page_count=2)
    actual_sha = compute_sha256_bytes(pdf_bytes)
    adapter = DirectUploadAdapter(custom_pdf_page_counter=lambda data: 5)

    bundle = adapter.acquire(
        publication_code="  SAKAL ",
        publication_name="Sakal",
        edition_code=" PUNE-MAIN ",
        publish_date=date(2026, 12, 5),
        filename="sakal_pune_20261205.pdf",
        payload=pdf_bytes,
        expected_sha256=actual_sha.upper(),
    )
    assert isinstance(adapter, BaseNewspaperAdapter)
    assert not isinstance(adapter, BaseIngestionAdapter)
    assert bundle.publication_code == "sakal"
    assert bundle.edition_code == "pune-main"
    assert bundle.expected_page_count == 5
    assert bundle.original_sha256 == actual_sha
    assert bundle.metadata["adapter_name"] == "direct_upload"

    with pytest.raises(PackageValidationError, match="SHA-256 mismatch"):
        adapter.acquire(
            publication_code="sakal",
            publication_name="Sakal",
            edition_code="pune",
            publish_date=date(2026, 12, 5),
            filename="sakal.pdf",
            payload=pdf_bytes,
            expected_sha256="0" * 64,
        )


def test_l1_service_blocks_when_pipeline_feature_flag_disabled(tmp_path: Path) -> None:
    disabled_settings = Settings(NEWSPAPER_PIPELINE_ENABLED=False, NEWSPAPER_STORAGE_ROOT=str(tmp_path))
    service = NewspaperAcquisitionService(settings=disabled_settings)
    storage = LocalNewspaperStorage(tmp_path)
    pdf_bytes = _make_synthetic_pdf(page_count=1)
    bundle = DirectUploadAdapter().acquire(
        publication_code="lokmat",
        publication_name="Lokmat",
        edition_code="nagpur",
        publish_date=date(2026, 12, 6),
        filename="lokmat.pdf",
        payload=pdf_bytes,
    )
    with pytest.raises(NewspaperPipelineDisabledError):
        # Should fail at feature-flag guard before touching any DB session
        service.register_bundle(None, storage, bundle)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# LEVEL 2 & LEVEL 3: Disposable PostgreSQL 16 + Private Storage Workflows
# ---------------------------------------------------------------------------


def test_l2_l3_end_to_end_pdf_and_zip_acquisition_dedup_conflict_and_rollback(
    pg16_engine,
    tmp_path: Path,
) -> None:
    storage = LocalNewspaperStorage(tmp_path / "private_newspaper_assets")
    settings = Settings(NEWSPAPER_PIPELINE_ENABLED=True, NEWSPAPER_STORAGE_ROOT=str(storage.root_dir))
    service = NewspaperAcquisitionService(settings=settings)
    adapter = DirectUploadAdapter()

    unique_suffix = uuid.uuid4().hex[:8]
    pub_code = f"loksatta_p3_{unique_suffix}"
    ed_date = date(2026, 12, 7)

    # --- L3 Flow A: Direct multi-page PDF upload -> validate -> register -> private store -> outbox ---
    pdf_bytes = _make_synthetic_pdf(page_count=3)
    pdf_bundle = adapter.acquire(
        publication_code=pub_code,
        publication_name=f"Loksatta {unique_suffix}",
        edition_code="mumbai-main",
        publish_date=ed_date,
        filename="loksatta_mumbai_3p.pdf",
        payload=pdf_bytes,
    )

    with Session(pg16_engine) as session:
        neo4j_before = session.execute(select(func.count(OutboxEvent.id))).scalar_one()

        outcome1: AcquisitionOutcome = service.register_bundle(session, storage, pdf_bundle)
        session.commit()

        assert outcome1.created is True
        assert outcome1.deduplicated is False
        assert outcome1.page_count == 3
        assert outcome1.outbox_jobs_created == 3
        assert outcome1.status == NewspaperEditionStatus.QUEUED.value
        assert outcome1.original_sha256 == pdf_bundle.original_sha256

        # Retrieve from DB + private storage
        loaded_ed = get_edition_with_pages(session, outcome1.edition_id)
        assert loaded_ed is not None
        assert [p.page_number for p in loaded_ed.pages] == [1, 2, 3]
        assert all(p.status == NewspaperPageStatus.PENDING.value for p in loaded_ed.pages)
        assert all(p.rendered_image_key is None for p in loaded_ed.pages)  # not pre-rendered yet

        retrieved_pdf = storage.read_bytes(loaded_ed.original_asset_key, expected_sha256=loaded_ed.original_sha256)
        assert retrieved_pdf == pdf_bytes

        # Dedicated newspaper_job_outbox rows created; zero writes to Neo4j outbox_events
        job_count = session.execute(
            select(func.count(NewspaperJobOutbox.id)).where(NewspaperJobOutbox.edition_id == loaded_ed.id)
        ).scalar_one()
        assert job_count == 3
        neo4j_after = session.execute(select(func.count(OutboxEvent.id))).scalar_one()
        assert neo4j_after == neo4j_before

        # --- L2 Deduplication: Re-uploading identical payload returns existing edition idempotently ---
        dedup_outcome = service.register_bundle(session, storage, pdf_bundle)
        assert dedup_outcome.created is False
        assert dedup_outcome.deduplicated is True
        assert dedup_outcome.edition_id == outcome1.edition_id
        assert dedup_outcome.outbox_jobs_created == 0

        # --- L2 Conflict: Same logical key with DIFFERENT SHA-256 raises DuplicateEditionConflictError ---
        altered_pdf = _make_synthetic_pdf(page_count=4)
        conflict_bundle = adapter.acquire(
            publication_code=pub_code,
            publication_name=f"Loksatta {unique_suffix}",
            edition_code="mumbai-main",
            publish_date=ed_date,
            filename="loksatta_mumbai_4p.pdf",
            payload=altered_pdf,
        )
        files_before_conflict = sorted(p for p in storage.root_dir.rglob("*") if p.is_file())
        with pytest.raises(DuplicateEditionConflictError, match="differs from incoming SHA-256"):
            service.register_bundle(session, storage, conflict_bundle)
        files_after_conflict = sorted(p for p in storage.root_dir.rglob("*") if p.is_file())
        assert files_before_conflict == files_after_conflict

    # --- L3 Flow B: ZIP package with naturally ordered PNG pages ---
    zip_bytes = _make_zip([("p10.png", PNG_1X1 + b"\x00"), ("p2.png", PNG_1X1 + b"\x01"), ("p1.png", PNG_1X1)])
    zip_bundle = adapter.acquire(
        publication_code=pub_code,
        publication_name=f"Loksatta {unique_suffix}",
        edition_code="pune-zip",
        publish_date=ed_date,
        filename="pune_pages.zip",
        payload=zip_bytes,
    )
    with Session(pg16_engine) as session:
        zip_outcome = service.register_bundle(session, storage, zip_bundle)
        session.commit()
        assert zip_outcome.created is True
        assert zip_outcome.page_count == 3
        assert zip_outcome.outbox_jobs_created == 3

        loaded_zip_ed = get_edition_with_pages(session, zip_outcome.edition_id)
        assert loaded_zip_ed is not None
        assert storage.read_bytes(loaded_zip_ed.original_asset_key, expected_sha256=zip_bundle.original_sha256) == zip_bytes
        for page, expected_bytes in zip(loaded_zip_ed.pages, [PNG_1X1, PNG_1X1 + b"\x01", PNG_1X1 + b"\x00"]):
            assert page.rendered_image_key is not None
            assert storage.read_bytes(page.rendered_image_key) == expected_bytes

    # --- L2 Failure & Orphan Cleanup: Simulated DB constraint failure after writing files ---
    orphan_pdf = _make_synthetic_pdf(page_count=2)
    bad_bundle = adapter.acquire(
        publication_code=pub_code,
        publication_name=f"Loksatta {unique_suffix}",
        edition_code="orphan-test",
        publish_date=ed_date,
        filename="orphan.pdf",
        payload=orphan_pdf,
    )
    # Corrupt edition_code inside copied metadata or inject failure via monkeypatch-like Session flush error:
    files_before_fail = sorted(p for p in storage.root_dir.rglob("*") if p.is_file())
    with Session(pg16_engine) as session:
        # Simulate mid-registration DB error after files are written to private storage
        from unittest.mock import patch

        with patch.object(session, "flush", side_effect=RuntimeError("simulated DB failure mid-registration")):
            with pytest.raises(RuntimeError, match="simulated DB failure"):
                service.register_bundle(session, storage, bad_bundle)
        session.rollback()

    files_after_fail = sorted(p for p in storage.root_dir.rglob("*") if p.is_file())
    assert files_before_fail == files_after_fail


# ---------------------------------------------------------------------------
# LEVEL 4: Regression, Security, Licensing & App-Isolation Checks
# ---------------------------------------------------------------------------


def test_l4_isolation_no_ocr_or_agpl_deps_in_api_requirements_and_no_upload_routes() -> None:
    import sys

    backend_dir = Path(__file__).resolve().parent.parent
    req_text = (backend_dir / "requirements.txt").read_text(encoding="utf-8").lower()
    for forbidden_pkg in ["pymupdf", "fitz", "paddleocr", "paddlepaddle", "pytesseract"]:
        assert forbidden_pkg not in req_text, f"Phase 3 must not add {forbidden_pkg} to backend/requirements.txt"

    # Newspaper acquisition module imports must not pull in OCR or PDF native binaries
    for mod in ["fitz", "pymupdf", "paddleocr", "paddle", "pytesseract"]:
        assert mod not in sys.modules, f"OCR/PDF binary module {mod!r} unexpectedly imported during Phase 3 tests"

    # Ensure no externally accessible /newspaper upload endpoints exist before Phase 0 auth sign-off
    from eureka.api.main import app

    route_paths = [getattr(route, "path", "") for route in app.routes]
    assert not any("newspaper" in p.lower() for p in route_paths), (
        f"Unexpected newspaper API route exposed before security sign-off: {route_paths}"
    )

    # Ensure default storage root is private (never under frontend/MCC/public)
    default_cfg = Settings()
    assert default_cfg.NEWSPAPER_PIPELINE_ENABLED is False
    assert "public" not in default_cfg.NEWSPAPER_STORAGE_ROOT.lower()
