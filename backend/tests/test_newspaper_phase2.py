"""Phase 2 verification suite (Levels 1-4) for Newspaper Database & Private Storage Foundation.

Covers:
- Level 1: Settings/feature flag, ORM instantiation, asset-key validation, SHA-256, safe storage, repositories.
- Level 2: Disposable PostgreSQL 16 (port 5433) migration upgrade/downgrade, FKs, unique/check constraints,
           pg_trgm GIN index, ownership claims, and DB rollback orphan-file cleanup.
- Level 3: End-to-end Phase 2 publication -> edition -> PDF -> pages -> PNGs -> outbox persistence & retrieval.
- Level 4: Isolation & integrity guarantees (zero writes to Neo4j outbox_events, unchanged Celery routing,
           feature flag default false, private non-public storage path).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eureka.core.celery_app import celery_app
from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import (
    INTENTIONAL_RAW_GIN_INDEXES,
    get_sanitized_url,
    validate_strict_migration_target,
)
from eureka.core.migration_ownership import get_active_claim, get_cluster_system_identifier
from eureka.newspaper import (
    AssetNotFoundError,
    InvalidAssetKeyError,
    LocalNewspaperStorage,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperExtractionMethod,
    NewspaperJobOutbox,
    NewspaperOutboxStatus,
    NewspaperPage,
    NewspaperPageStatus,
    NewspaperPublication,
    NewspaperStorageError,
    StorageIntegrityError,
    compute_sha256_bytes,
    validate_asset_key,
)
from eureka.newspaper.repositories import (
    NewspaperPipelineDisabledError,
    create_edition,
    create_page,
    enqueue_outbox_job,
    get_edition_by_logical_key,
    get_edition_with_pages,
    get_or_create_publication,
    list_active_publications,
    persist_edition_bundle_with_assets,
    require_newspaper_pipeline_enabled,
    search_pages_trigram,
)
from eureka.newspaper.storage import build_original_asset_key, build_page_image_key

RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")
TEST_SIGNING_KEY = "a1b2c3d4e5f67890123456789abcdef0a1b2c3d4e5f67890123456789abcdef0"


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="module")
def pg16_engine():
    """Connect strictly to the disposable PostgreSQL 16 container (port 5433); never SQLite or 5432."""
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

    cfg = _build_alembic_cfg(valid_url)
    command.upgrade(cfg, "head")
    try:
        yield engine
    finally:
        if engine is not None:
            engine.dispose()


def _build_alembic_cfg(db_url: str) -> Config:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _make_downgrade_token(conn, target_rev: str, authorized_objects: list[str]) -> str:
    cluster_id = str(get_cluster_system_identifier(conn))
    payload = {
        "cluster_id": cluster_id,
        "target_revision": target_rev,
        "operation": "DOWNGRADE_DROP",
        "authorized_objects": authorized_objects,
        "expires_at": time.time() + 1800,
        "nonce": str(uuid.uuid4()),
    }
    payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode("utf-8")).decode("utf-8").rstrip("=")
    sig = hmac.new(bytes.fromhex(TEST_SIGNING_KEY), payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"v1.{payload_b64}.{sig}"


# ---------------------------------------------------------------------------
# LEVEL 1: Configuration, ORM Models, Storage Safety & Checksums
# ---------------------------------------------------------------------------


def test_l1_settings_feature_flag_default_disabled_and_fault_tolerant(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings()
    assert cfg.NEWSPAPER_PIPELINE_ENABLED is False
    assert cfg.NEWSPAPER_STORAGE_ROOT == "./var/newspaper_assets"
    assert cfg.NEWSPAPER_OCR_LEASE_SECONDS == 300
    assert cfg.NEWSPAPER_OCR_MAX_ATTEMPTS == 3
    assert cfg.newspaper_is_configured_safely is True

    # Invalid newspaper config when disabled must NOT crash Settings() / core EUREKA app
    monkeypatch.setenv("NEWSPAPER_PIPELINE_ENABLED", "false")
    monkeypatch.setenv("NEWSPAPER_STORAGE_ROOT", "   ")
    monkeypatch.setenv("NEWSPAPER_OCR_LEASE_SECONDS", "5")
    get_settings.cache_clear()
    bad_disabled = get_settings()
    assert bad_disabled.NEWSPAPER_PIPELINE_ENABLED is False
    assert bad_disabled.newspaper_is_configured_safely is False

    with pytest.raises(NewspaperPipelineDisabledError):
        require_newspaper_pipeline_enabled(bad_disabled)


def test_l1_settings_enabled_validates_safely(tmp_path: Path) -> None:
    enabled_cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT=str(tmp_path / "priv_assets"),
    )
    assert require_newspaper_pipeline_enabled(enabled_cfg) is enabled_cfg

    invalid_enabled_cfg = Settings(
        NEWSPAPER_PIPELINE_ENABLED=True,
        NEWSPAPER_STORAGE_ROOT="",
    )
    with pytest.raises(RuntimeError, match="incomplete or invalid"):
        require_newspaper_pipeline_enabled(invalid_enabled_cfg)


def test_l1_orm_models_generic_engine_fields_and_relationships() -> None:
    pub_id = uuid.uuid4()
    pub = NewspaperPublication(
        id=pub_id,
        code="loksatta",
        display_name="Loksatta",
        language="mr",
        is_active=True,
    )
    ed_id = uuid.uuid4()
    edition = NewspaperEdition(
        id=ed_id,
        publication_id=pub_id,
        edition_code="mumbai",
        publish_date=date(2026, 12, 13),
        source_type="direct_upload",
        original_asset_key="originals/loksatta/2026/12/13/mumbai/source_abc.pdf",
        original_sha256="a" * 64,
        expected_page_count=12,
        status=NewspaperEditionStatus.REGISTERED.value,
        metadata_json={"license": "DGIPR-AUTH"},
    )
    page_id = uuid.uuid4()
    page = NewspaperPage(
        id=page_id,
        edition_id=ed_id,
        page_number=1,
        rendered_image_key="pages/loksatta/2026/12/13/mumbai/page_0001_xyz.png",
        rendered_image_sha256="b" * 64,
        ocr_text=None,
        extraction_method=None,
        ocr_engine=None,
        ocr_model_version=None,
        confidence=None,
        status=NewspaperPageStatus.PENDING.value,
        attempt_count=0,
    )
    job = NewspaperJobOutbox(
        id=uuid.uuid4(),
        edition_id=ed_id,
        page_id=page_id,
        job_type="PAGE_OCR",
        payload={"page_number": 1},
        status=NewspaperOutboxStatus.PENDING.value,
        attempts=0,
        available_at=datetime.now(timezone.utc),
    )
    assert pub.code == "loksatta"
    assert edition.expected_page_count == 12
    assert page.ocr_engine is None and page.extraction_method is None
    assert job.status == NewspaperOutboxStatus.PENDING.value


def test_l1_asset_key_validation_rejects_traversal_and_unsafe_paths() -> None:
    valid = validate_asset_key("originals/loksatta/2026/12/13/mumbai/source_1234.pdf")
    assert valid == "originals/loksatta/2026/12/13/mumbai/source_1234.pdf"

    for bad_key in (
        "",
        "/abs/originals/a.pdf",
        "originals/../secret.pdf",
        "originals\\loksatta\\a.pdf",
        "originals/C:evil.pdf",
        "public/loksatta/a.pdf",
        "originals/loksatta/malware.exe",
        "originals/loksatta/a\x00.pdf",
        "originals",
    ):
        with pytest.raises(InvalidAssetKeyError):
            validate_asset_key(bad_key)

    key = build_original_asset_key(
        publication_code="Loksatta!",
        publish_date=date(2026, 12, 13),
        edition_code="Mumbai City",
        sha256_hex="f" * 64,
        extension=".pdf",
    )
    assert key.startswith("originals/loksatta/2026/12/13/mumbai-city/")
    assert key.endswith(".pdf")

    img_key = build_page_image_key(
        publication_code="sakal",
        publish_date=date(2026, 12, 13),
        edition_code="pune",
        page_number=3,
    )
    assert img_key.startswith("pages/sakal/2026/12/13/pune/page_0003_")
    assert img_key.endswith(".png")


def test_l1_local_storage_write_read_checksum_and_orphan_cleanup(tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "private_store")
    payload = b"%PDF-1.4\n%synthetic-phase2-fixture\n"
    expected_sha = compute_sha256_bytes(payload)
    key = build_original_asset_key(
        publication_code="lokmat",
        publish_date=date(2026, 12, 13),
        edition_code="nagpur",
        sha256_hex=expected_sha,
    )

    rec = storage.store_bytes(key, payload, expected_sha256=expected_sha, content_type="application/pdf")
    assert rec.sha256 == expected_sha
    assert rec.size_bytes == len(payload)
    assert storage.exists(key) is True
    assert storage.verify_integrity(key, expected_sha) is True
    assert storage.verify_integrity(key, "0" * 64) is False
    assert storage.read_bytes(key, expected_sha256=expected_sha) == payload

    with pytest.raises(StorageIntegrityError):
        storage.read_bytes(key, expected_sha256="0" * 64)

    with pytest.raises(AssetNotFoundError):
        storage.read_bytes("pages/lokmat/2026/12/13/nagpur/missing.png")

    with pytest.raises(NewspaperStorageError):
        storage.store_bytes(key, payload, overwrite=False)

    removed = storage.cleanup_orphans([key, "pages/lokmat/2026/12/13/nagpur/nonexistent.png", "../bad.pdf"])
    assert removed == [key]
    assert storage.exists(key) is False


# ---------------------------------------------------------------------------
# LEVEL 2: PostgreSQL 16 Integration, Migrations, Constraints, pg_trgm & Rollback
# ---------------------------------------------------------------------------


def test_l2_postgresql_schema_ownership_indexes_and_pg_trgm(pg16_engine) -> None:
    with pg16_engine.connect() as conn:
        inspector = sa.inspect(conn)
        for tbl in (
            "newspaper_publications",
            "newspaper_editions",
            "newspaper_pages",
            "newspaper_job_outbox",
        ):
            assert inspector.has_table(tbl), f"Missing table {tbl}"
            claim = get_active_claim(conn, "table", tbl)
            assert claim is not None
            assert claim["revision"] == "007_newspaper_foundation"

        # pg_trgm extension active
        has_trgm = conn.execute(text("SELECT count(*) FROM pg_extension WHERE extname = 'pg_trgm';")).scalar()
        assert has_trgm == 1

        # GIN trigram index on newspaper_pages.ocr_text registered & present
        assert "ix_newspaper_pages_ocr_text_trgm" in INTENTIONAL_RAW_GIN_INDEXES
        idx_def = conn.execute(
            text(
                "SELECT indexdef FROM pg_indexes WHERE tablename = 'newspaper_pages' "
                "AND indexname = 'ix_newspaper_pages_ocr_text_trgm';"
            )
        ).scalar()
        assert idx_def is not None
        assert "using gin" in idx_def.lower()
        assert "gin_trgm_ops" in idx_def.lower()

        # Operational outbox poll index exists
        outbox_idxs = {i["name"] for i in inspector.get_indexes("newspaper_job_outbox")}
        assert "ix_newspaper_job_outbox_dispatch_poll" in outbox_idxs


def test_l2_disposable_downgrade_zero_drop_and_authorized_downgrade_cycle(pg16_engine) -> None:
    valid_url = validate_strict_migration_target(RAW_TEST_URL or "")
    cfg = _build_alembic_cfg(valid_url)

    # Start from a clean disposable 006->007 upgrade so all 4 tables hold 'created' ownership claims
    with pg16_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()
    command.upgrade(cfg, "006_reconcile_ownership")
    command.upgrade(cfg, "head")

    # 1. Authorized downgrade cleanly drops all 4 Newspaper tables + restores on upgrade
    target_objs = [
        "public.table..newspaper_job_outbox",
        "public.table..newspaper_pages",
        "public.table..newspaper_editions",
        "public.table..newspaper_publications",
    ]
    with pg16_engine.connect() as conn:
        token = _make_downgrade_token(conn, "006_reconcile_ownership", target_objs)

    os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
    os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token
    try:
        command.downgrade(cfg, "006_reconcile_ownership")
        with pg16_engine.connect() as conn:
            inspector = sa.inspect(conn)
            for tbl in (
                "newspaper_publications",
                "newspaper_editions",
                "newspaper_pages",
                "newspaper_job_outbox",
            ):
                assert not inspector.has_table(tbl), f"{tbl} should be dropped during authorized downgrade"
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)

    # Re-upgrade cleanly to 007
    command.upgrade(cfg, "head")

    # 2. Downgrade without auth token preserves tables under zero-drop default, then re-upgrades cleanly
    os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
    command.downgrade(cfg, "006_reconcile_ownership")
    with pg16_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("newspaper_publications")
        assert inspector.has_table("newspaper_job_outbox")

    command.upgrade(cfg, "head")
    with pg16_engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
        assert ver == "014_merge_newspaper"
        inspector = sa.inspect(conn)
        assert inspector.has_table("newspaper_pages")


def test_l2_postgresql_constraints_and_orphan_cleanup_on_rollback(pg16_engine, tmp_path: Path) -> None:
    storage = LocalNewspaperStorage(tmp_path / "store")
    uniq = uuid.uuid4().hex[:8]
    pub_code = f"testpub_{uniq}"

    with Session(pg16_engine) as session:
        pub, created = get_or_create_publication(session, code=pub_code, display_name=f"Test Pub {uniq}")
        assert created is True
        session.commit()

        # Duplicate publication code rejected
        session.add(NewspaperPublication(code=pub_code, display_name="Duplicate"))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

        # Invalid FK rejected
        with pytest.raises(IntegrityError):
            create_edition(
                session,
                publication_id=uuid.uuid4(),
                edition_code="mumbai",
                publish_date=date(2026, 12, 13),
                source_type="direct_upload",
                original_asset_key="originals/x/2026/12/13/y/a.pdf",
                original_sha256="c" * 64,
                expected_page_count=1,
            )
        session.rollback()

        # Check constraint expected_page_count >= 1 rejected
        pub_row, _ = get_or_create_publication(session, code=pub_code, display_name=f"Test Pub {uniq}")
        with pytest.raises(IntegrityError):
            create_edition(
                session,
                publication_id=pub_row.id,
                edition_code="mumbai",
                publish_date=date(2026, 12, 13),
                source_type="direct_upload",
                original_asset_key="originals/x/2026/12/13/y/a.pdf",
                original_sha256="c" * 64,
                expected_page_count=0,
            )
        session.rollback()

    # Register valid edition in tx 1, then attempt duplicate edition bundle in tx 2 -> verify orphan cleanup!
    with Session(pg16_engine) as session:
        ed, _, _ = persist_edition_bundle_with_assets(
            session,
            storage,
            publication_code=pub_code,
            publication_name=f"Test Pub {uniq}",
            edition_code="pune",
            publish_date=date(2026, 12, 13),
            source_type="direct_upload",
            original_payload=b"%PDF-1.4 valid first",
            page_images=[(1, b"\x89PNG\r\n\x1a\npage1")],
        )
        session.commit()
        first_orig = ed.original_asset_key

    assert storage.exists(first_orig) is True

    # Force DB unique violation on duplicate (publication_id, edition_code, publish_date)
    second_payload = b"%PDF-1.4 duplicate edition attempt"
    with Session(pg16_engine) as session:
        with pytest.raises(IntegrityError):
            persist_edition_bundle_with_assets(
                session,
                storage,
                publication_code=pub_code,
                publication_name=f"Test Pub {uniq}",
                edition_code="pune",
                publish_date=date(2026, 12, 13),
                source_type="direct_upload",
                original_payload=second_payload,
                page_images=[(1, b"\x89PNG\r\n\x1a\ndup")],
            )
        session.rollback()

    # Only first edition's original + 1 page image exist on disk; failed tx's 2 files cleaned up
    all_files = [p for p in (tmp_path / "store").rglob("*") if p.is_file()]
    assert len(all_files) == 2

    # Clean test rows
    with Session(pg16_engine) as session:
        pub_row = session.execute(sa.select(NewspaperPublication).where(NewspaperPublication.code == pub_code)).scalar_one()
        # FK RESTRICT must block deleting publication while edition exists
        session.delete(pub_row)
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()

        ed_row = session.execute(
            sa.select(NewspaperEdition).where(NewspaperEdition.publication_id == pub_row.id)
        ).scalar_one()
        session.delete(ed_row)
        session.flush()
        session.delete(pub_row)
        session.commit()


# ---------------------------------------------------------------------------
# LEVEL 3 & LEVEL 4: E2E Persistence/Retrieval Workflow & System Isolation
# ---------------------------------------------------------------------------


def test_l3_l4_end_to_end_database_storage_workflow_and_isolation(pg16_engine, tmp_path: Path) -> None:
    # Level 4 precondition: Existing Neo4j outbox_events count before test
    with pg16_engine.connect() as conn:
        outbox_events_before = conn.execute(text("SELECT count(*) FROM outbox_events;")).scalar()

    storage = LocalNewspaperStorage(tmp_path / "e2e_store")
    uniq = uuid.uuid4().hex[:8]
    pub_code = f"loksatta_e2e_{uniq}"
    pdf_bytes = b"%PDF-1.4\n%synthetic-edition-payload\n"
    page1_png = b"\x89PNG\r\n\x1a\npage-1-image-bytes"
    page2_png = b"\x89PNG\r\n\x1a\npage-2-image-bytes"

    # 1-6. Create publication, edition, PDF asset, pages, page image assets, and outbox jobs
    with Session(pg16_engine) as session:
        edition, pages, jobs = persist_edition_bundle_with_assets(
            session,
            storage,
            publication_code=pub_code,
            publication_name=f"Loksatta E2E {uniq}",
            edition_code="mumbai",
            publish_date=date(2026, 12, 13),
            source_type="direct_upload",
            source_reference="loksatta_mumbai_20261213.pdf",
            original_payload=pdf_bytes,
            page_images=[(1, page1_png), (2, page2_png)],
            expected_page_count=2,
            metadata_json={"authorization_ref": "DGIPR-TEST"},
        )
        # Simulate populating generic engine-agnostic OCR provenance on page 1 for pg_trgm search check
        pages[0].ocr_text = f"महाराष्ट्र शासन मुंबई विकास प्रकल्प अहवाल {uniq}"
        pages[0].extraction_method = NewspaperExtractionMethod.OCR.value
        pages[0].ocr_engine = "benchmark_pending_generic"
        pages[0].ocr_model_version = "generic-v1"
        pages[0].confidence = 0.94
        pages[0].status = NewspaperPageStatus.COMPLETED.value
        session.commit()
        edition_id = edition.id

    # 7-10. Retrieve metadata, search via pg_trgm/ILIKE, read & verify assets via internal storage
    with Session(pg16_engine) as session:
        active_pubs = list_active_publications(session)
        assert any(p.code == pub_code for p in active_pubs)

        loaded = get_edition_with_pages(session, edition_id)
        assert loaded is not None
        assert loaded.publication.code == pub_code
        assert [p.page_number for p in loaded.pages] == [1, 2]
        assert loaded.original_sha256 == compute_sha256_bytes(pdf_bytes)

        by_key = get_edition_by_logical_key(
            session,
            publication_id=loaded.publication_id,
            edition_code="mumbai",
            publish_date=date(2026, 12, 13),
        )
        assert by_key is not None and by_key.id == edition_id

        # Internal storage asset retrieval with SHA-256 verification
        assert storage.read_bytes(loaded.original_asset_key, expected_sha256=loaded.original_sha256) == pdf_bytes
        assert storage.read_bytes(loaded.pages[0].rendered_image_key, expected_sha256=loaded.pages[0].rendered_image_sha256) == page1_png
        assert storage.read_bytes(loaded.pages[1].rendered_image_key, expected_sha256=loaded.pages[1].rendered_image_sha256) == page2_png

        # Trigram-backed text search
        hits = search_pages_trigram(session, query=f"प्रकल्प अहवाल {uniq}", publication_code=pub_code)
        assert len(hits) == 1
        assert hits[0].id == loaded.pages[0].id

        # Check dedicated newspaper_job_outbox rows
        job_count = session.execute(
            sa.select(sa.func.count(NewspaperJobOutbox.id)).where(NewspaperJobOutbox.edition_id == edition_id)
        ).scalar()
        assert job_count == 2

    # Level 4 assertions
    with pg16_engine.connect() as conn:
        outbox_events_after = conn.execute(text("SELECT count(*) FROM outbox_events;")).scalar()
        assert outbox_events_after == outbox_events_before, "Newspaper persistence must NEVER write to Neo4j outbox_events!"

    # Existing general worker queues & non-newspaper task routes remain strictly isolated
    queue_names = {q.name for q in (celery_app.conf.task_queues or ())}
    assert {"default", "quad_ingestion", "irf_binding", "processor", "outbox"}.issubset(queue_names)
    for route_pattern, route_cfg in (celery_app.conf.task_routes or {}).items():
        if not route_pattern.startswith("eureka.newspaper."):
            assert route_cfg.get("queue") != "newspaper_ocr"

    # Default storage path must not live inside public frontend static assets
    default_storage = Settings().NEWSPAPER_STORAGE_ROOT
    assert "frontend" not in default_storage.lower() and "public" not in default_storage.lower()

    # Clean up test fixture records
    with Session(pg16_engine) as session:
        ed_row = session.get(NewspaperEdition, edition_id)
        pub_row = session.get(NewspaperPublication, ed_row.publication_id)
        session.delete(ed_row)
        session.flush()
        session.delete(pub_row)
        session.commit()
