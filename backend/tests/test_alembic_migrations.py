"""Automated integration tests for Alembic database migrations.

Validates EUREKA-DESIGN-2026-004:
1. Clean upgrade to head on PostgreSQL 16 (014_merge_newspaper).
2. Complete ORM schema coverage across all 55 tables (OrmBase + DbBase).
3. Schema repair verification:
   - pillar_score_snapshots: district_id and district_name
   - raw_events: unique index on (source_id, payload_hash)
   - media_events: schema, B-Tree indexes, and FTS/trigram GIN indexes
4. Zero missing tables in autogenerate compare_metadata.
5. In-database ownership ledger and audit journal validation.
6. Test suites T-01 through T-18:
   - Greenfield bootstrap ordering.
   - Brownfield adoption and unknown provenance.
   - Zero-drop default policy and external authorization gate.
   - Multi-revision modification chains and reverse-order downgrade.
   - Re-upgrade idempotency and crash/rollback consistency.
"""

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Optional, List, Dict, Any, Union, Sequence
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, text
from alembic.config import Config
from alembic import command
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata

# Ensure backend/scripts is on sys.path
backend_scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
if str(backend_scripts_dir) not in sys.path:
    sys.path.insert(0, str(backend_scripts_dir))

from eureka.models import Base
from eureka.db.models import Base as DbBase
from eureka.core.db_resolution import (
    validate_test_database_target,
    validate_strict_migration_target,
    get_sanitized_url,
    include_object,
    INTENTIONAL_RAW_GIN_INDEXES,
)
from eureka.core.migration_ownership import (
    ensure_ledger_tables,
    record_ownership_claim,
    get_active_claim,
    revert_ownership_claim,
    get_cluster_system_identifier,
    check_incoming_dependencies,
    check_column_dependencies,
    reconcile_post_crash_state,
    TELEMETRY_LOG_PATH,
)
from init_databases import init_relational_database

# Authoritative test database on local PostgreSQL 16 cluster
RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")
TEST_SIGNING_KEY = "a1b2c3d4e5f67890123456789abcdef0a1b2c3d4e5f67890123456789abcdef0"


def make_test_auth_token(
    conn,
    target_rev: str,
    authorized_objects,
    valid_seconds: int = 1800,
    signing_key: str = TEST_SIGNING_KEY,
    cluster_id_override: Optional[str] = None,
    operation: str = "DOWNGRADE_DROP",
    nonce: Optional[str] = None,
) -> str:
    """Generates an authenticated HMAC-SHA256 authorization token valid for the active test database."""
    import base64
    import hashlib
    import hmac
    import json

    cluster_id = cluster_id_override or get_cluster_system_identifier(conn)
    expiry = time.time() + valid_seconds
    token_nonce = nonce or str(uuid.uuid4())
    objs = authorized_objects if isinstance(authorized_objects, list) else [authorized_objects]

    payload = {
        "cluster_id": str(cluster_id),
        "target_revision": target_rev,
        "operation": operation,
        "authorized_objects": objs,
        "expires_at": expiry,
        "nonce": token_nonce,
    }
    payload_json = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode('utf-8')).decode('utf-8').rstrip('=')
    key_bytes = bytes.fromhex(signing_key)
    sig = hmac.new(key_bytes, payload_b64.encode('utf-8'), hashlib.sha256).hexdigest()
    return f"v1.{payload_b64}.{sig}"


@pytest.fixture(scope="module")
def pg_engine():
    """Ensure test database is explicitly configured, safe, and available."""
    if not RAW_TEST_URL:
        pytest.skip(
            "EUREKA_TEST_DB_URL is not set. Migration integration tests require an explicit, "
            "disposable test database to prevent accidental data destruction."
        )

    # Strict safety validation: enforces exact database 'eureka_migration_disposable' on port 5433 with PG16
    valid_test_url = validate_strict_migration_target(RAW_TEST_URL)

    engine = None
    try:
        engine = create_engine(valid_test_url)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        if engine is not None:
            engine.dispose()
        pytest.skip(f"PostgreSQL 16 not reachable at {get_sanitized_url(valid_test_url)}: {type(exc).__name__}")

    try:
        yield engine
    finally:
        if engine is not None:
            engine.dispose()


@pytest.fixture(scope="module")
def alembic_cfg():
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set.")
    valid_test_url = validate_strict_migration_target(RAW_TEST_URL)

    backend_dir = Path(__file__).resolve().parent.parent
    ini_path = backend_dir / "alembic.ini"
    scripts_path = backend_dir / "alembic"

    cfg = Config(str(ini_path))
    cfg.set_main_option("script_location", str(scripts_path))
    cfg.set_main_option("sqlalchemy.url", valid_test_url)
    return cfg


def test_01_clean_upgrade_to_head(alembic_cfg, pg_engine):
    """Test that alembic upgrade head runs cleanly from base to head on a validated test database."""
    validate_test_database_target(str(pg_engine.url))

    with pg_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()

    command.upgrade(alembic_cfg, "head")

    with pg_engine.connect() as conn:
        ver_res = conn.execute(text("SELECT version_num FROM alembic_version;")).fetchall()
        assert len(ver_res) == 1
        assert ver_res[0][0] == "014_merge_newspaper"


def test_02_all_orm_tables_exist(pg_engine):
    """Verify that all 55 ORM tables (53 OrmBase + 2 DbBase) exist in PostgreSQL."""
    expected_tables = set(Base.metadata.tables.keys()) | set(DbBase.metadata.tables.keys())
    assert len(expected_tables) == 55, f"Expected 55 ORM tables, got {len(expected_tables)}"

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        actual_tables = set(inspector.get_table_names(schema="public"))

        missing_tables = expected_tables - actual_tables
        assert not missing_tables, f"Missing tables after upgrade head: {missing_tables}"


def test_03_pillar_score_snapshots_repaired(pg_engine):
    """Verify pillar_score_snapshots contains district_id and district_name with indexes."""
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        columns = {c["name"]: c for c in inspector.get_columns("pillar_score_snapshots")}
        assert "district_id" in columns, "district_id column missing from pillar_score_snapshots"
        assert "district_name" in columns, "district_name column missing from pillar_score_snapshots"

        indexes = {idx["name"]: idx for idx in inspector.get_indexes("pillar_score_snapshots")}
        assert "ix_pillar_score_snapshots_district_id" in indexes
        assert "ix_pillar_score_snapshots_district_name" in indexes


def test_04_raw_events_unique_constraint(pg_engine):
    """Verify raw_events has a unique index on (source_id, payload_hash)."""
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
        assert "ix_raw_events_source_hash" in indexes
        idx = indexes["ix_raw_events_source_hash"]
        assert idx["unique"] is True, "ix_raw_events_source_hash index must be unique"
        assert set(idx["column_names"]) == {"source_id", "payload_hash"}


def test_05_media_events_structure_and_indexes(pg_engine):
    """Verify media_events exists with required columns, B-tree indexes, and GIN FTS/trgm indexes."""
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("media_events")

        cols = {c["name"] for c in inspector.get_columns("media_events")}
        required_cols = {
            "record_id", "district", "event_type", "english_content",
            "event_timestamp", "turnaround_time_mins", "sentiment_score", "crisis_resolved"
        }
        assert required_cols.issubset(cols), f"media_events missing columns: {required_cols - cols}"

        res = conn.execute(text(
            "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'media_events';"
        )).fetchall()
        index_defs = {row[0]: row[1] for row in res}

        assert "ix_media_events_record_id" in index_defs
        assert "ix_media_events_district" in index_defs
        assert "ix_media_events_event_type" in index_defs
        assert "ix_media_events_fts" in index_defs
        assert "ix_media_events_trgm" in index_defs
        assert "using gin" in index_defs["ix_media_events_fts"].lower()
        assert "using gin" in index_defs["ix_media_events_trgm"].lower()


def test_06_autogenerate_produces_zero_missing_tables_and_protects_gin(pg_engine):
    """Verify that compare_metadata finds no missing tables and protects intentional GIN indexes."""
    with pg_engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": include_object})
        diff = compare_metadata(
            ctx,
            [Base.metadata, DbBase.metadata],
        )
        added_tables = [item[1].name for item in diff if item[0] == "add_table"]
        assert not added_tables, f"Alembic detected missing tables: {added_tables}"

        dropped_indexes = [item[1].name for item in diff if item[0] == "remove_index"]
        gin_in_dropped = set(dropped_indexes).intersection(INTENTIONAL_RAW_GIN_INDEXES)
        assert not gin_in_dropped, f"Intentional GIN indexes proposed for removal: {gin_in_dropped}"


def test_t01_stamped_005_mixed_provenance_upgrade_006(alembic_cfg, pg_engine):
    """T-01: A database stamped at 005 with pre-existing data upgrades cleanly to 006."""
    # Downgrade to 005
    command.downgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        # Pre-seed records into divisions
        conn.execute(text("""
            INSERT INTO divisions (division_code, name_en, name_mr, display_order, is_active)
            VALUES ('DIV-T01', 'Test Division', 'चाचणी विभाग', 99, true)
            ON CONFLICT (division_code) DO NOTHING;
        """))
        conn.commit()

    # Upgrade to 006 (preserving 005->006 adoption verification), then restore the merged head
    command.upgrade(alembic_cfg, "006_reconcile_ownership")

    with pg_engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
        assert ver == "006_reconcile_ownership"

        # Check that pre-existing record survived
        cnt = conn.execute(text("SELECT count(*) FROM divisions WHERE division_code = 'DIV-T01';")).scalar()
        assert cnt == 1

    command.upgrade(alembic_cfg, "head")


def test_t02_unknown_ownership_fail_closed_downgrade(alembic_cfg, pg_engine):
    """T-02: Objects with unknown ownership are strictly preserved on downgrade."""
    with pg_engine.connect() as conn:
        ensure_ledger_tables(conn)
        # Create a custom table with unknown status
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS test_custom_analytics (id SERIAL PRIMARY KEY, note TEXT);
            INSERT INTO test_custom_analytics (note) VALUES ('persisted analytics row');
        """))
        record_ownership_claim(
            conn,
            revision="005_harmonize_domain_schema",
            revision_order=500,
            object_type="table",
            object_name="test_custom_analytics",
            lifecycle_status="unknown",
        )
        conn.commit()

    # Downgrade to 003
    command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("test_custom_analytics")
        cnt = conn.execute(text("SELECT count(*) FROM test_custom_analytics;")).scalar()
        assert cnt == 1

        # Clean up custom test table
        conn.execute(text("DROP TABLE test_custom_analytics;"))
        conn.commit()

    # Restore to head
    command.upgrade(alembic_cfg, "head")


def test_t03_missing_ledger_during_complete_downgrade_chain(alembic_cfg, pg_engine):
    """T-03: Missing ledger table forces fail-closed preservation of all domain tables."""
    # Downgrade to 005
    command.downgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        # Simulate missing ledger table
        conn.execute(text("DROP TABLE IF EXISTS _alembic_object_ownership CASCADE;"))
        conn.commit()

    # Downgrade to 003
    command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        # Fail-closed: domain tables must NOT be dropped when ledger is missing!
        assert inspector.has_table("divisions")
        assert inspector.has_table("districts")
        assert inspector.has_table("users")

    # Restore to head
    command.upgrade(alembic_cfg, "head")


def test_t05_populated_created_table_blocks_unauthorized_drop(alembic_cfg, pg_engine):
    """T-05: Zero-Drop default preserves created tables if no authorization token is supplied."""
    # Ensure database is at head
    command.upgrade(alembic_cfg, "head")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("extracted_entities")
        # Insert a record
        conn.execute(text("""
            INSERT INTO extracted_entities (id, name, category, properties)
            VALUES ('ent-test-t05', 'Test Entity', 'GovDept', '{}'::jsonb)
            ON CONFLICT (id) DO NOTHING;
        """))
        conn.commit()

    # Ensure no auth token is set
    os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)

    # Downgrade to 003 without token
    command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        # Zero-drop default: table must be preserved!
        assert inspector.has_table("extracted_entities")
        cnt = conn.execute(text("SELECT count(*) FROM extracted_entities WHERE id = 'ent-test-t05';")).scalar()
        assert cnt == 1

    # Restore to head
    command.upgrade(alembic_cfg, "head")


def test_t06_explicitly_authorized_destructive_downgrade(alembic_cfg, pg_engine):
    """T-06: Valid cryptographic authorization token permits dropping a created object on downgrade."""
    with pg_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()

    command.upgrade(alembic_cfg, "head")

    target_objs = [
        "public.table..extracted_entities",
        "public.table..entity_mentions",
        "public.table..extracted_relations",
        "public.table..extraction_checkpoints",
    ]

    with pg_engine.connect() as conn:
        token = make_test_auth_token(conn, "003_meeting_changes_foundation", target_objs)
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            # Authorized drop: extracted_entities was dropped
            assert not inspector.has_table("extracted_entities")
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)

    # Restore to head
    command.upgrade(alembic_cfg, "head")


def test_t08_repeated_downgrade_reupgrade_cycle(alembic_cfg, pg_engine):
    """T-08: Repeated downgrade/re-upgrade cycles maintain zero drift and preserve adopted tables."""
    for cycle in range(2):
        command.downgrade(alembic_cfg, "003_meeting_changes_foundation")
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("divisions")
            assert inspector.has_table("districts")

        command.upgrade(alembic_cfg, "head")
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("divisions")
            assert inspector.has_table("districts")
            assert inspector.has_table("extracted_entities")


def test_t10_greenfield_bootstrap_ordering(alembic_cfg, pg_engine):
    """T-10: ensure_ledger_tables bootstraps non-circularly from empty schema."""
    with pg_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()

    # Upgrade to 004 directly
    command.upgrade(alembic_cfg, "004_text_search_and_extraction")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("_alembic_object_ownership")
        assert inspector.has_table("_alembic_ownership_journal")
        assert inspector.has_table("extracted_entities")

        # Verify active claim recorded
        claim = get_active_claim(conn, "table", "extracted_entities")
        assert claim is not None
        assert claim["lifecycle_status"] == "created"

    # Complete upgrade to head
    command.upgrade(alembic_cfg, "head")


def test_t11_multi_revision_modification_chain(alembic_cfg, pg_engine):
    """T-11: Modification chain on raw_events index: 001 non-unique -> 005 unique -> revert."""
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        idx = {i["name"]: i for i in inspector.get_indexes("raw_events")}["ix_raw_events_source_hash"]
        assert idx["unique"] is True

    # Downgrade to 004
    command.downgrade(alembic_cfg, "004_text_search_and_extraction")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        idx = {i["name"]: i for i in inspector.get_indexes("raw_events")}["ix_raw_events_source_hash"]
        assert idx["unique"] is False, "Index should revert to non-unique on 005 downgrade!"

    # Re-upgrade to head
    command.upgrade(alembic_cfg, "head")
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        idx = {i["name"]: i for i in inspector.get_indexes("raw_events")}["ix_raw_events_source_hash"]
        assert idx["unique"] is True


def test_t12_empty_table_zero_drop_default(alembic_cfg, pg_engine):
    """T-12: Zero-drop default preserves empty tables on downgrade when no authorization token is supplied."""
    command.upgrade(alembic_cfg, "head")

    with pg_engine.connect() as conn:
        # Clear rows from scoring_config_versions
        conn.execute(text("DELETE FROM scoring_config_versions;"))
        conn.commit()

    os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)

    # Downgrade to 004
    command.downgrade(alembic_cfg, "004_text_search_and_extraction")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        # Even though empty, table must be preserved under zero-drop default!
        assert inspector.has_table("scoring_config_versions")

    # Restore to head
    command.upgrade(alembic_cfg, "head")


def test_t13_invalid_expired_authorization_token_rejected(alembic_cfg, pg_engine):
    """T-13: Expired, forged, or incorrectly signed authorization tokens are rejected and block drops."""
    with pg_engine.connect() as conn:
        # 1. Expired signed token (valid seconds = -100)
        expired_token = make_test_auth_token(
            conn,
            "004_text_search_and_extraction",
            ["public.table..scoring_config_versions"],
            valid_seconds=-100,
        )
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = expired_token

    try:
        command.downgrade(alembic_cfg, "004_text_search_and_extraction")

        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            # Table must be preserved because token is expired!
            assert inspector.has_table("scoring_config_versions")

        # 2. Forged signature token
        parts = expired_token.split(".")
        forged_token = f"{parts[0]}.{parts[1]}.0000000000000000000000000000000000000000000000000000000000000000"
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = forged_token

        command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("scoring_config_versions")
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)

    command.upgrade(alembic_cfg, "head")


def test_t14_database_identity_mismatch_token_rejected(alembic_cfg, pg_engine):
    """T-14: Token with mismatched cluster system_identifier or missing signing key is rejected."""
    with pg_engine.connect() as conn:
        mismatched_token = make_test_auth_token(
            conn,
            "004_text_search_and_extraction",
            ["public.table..scoring_config_versions"],
            cluster_id_override="9999999999999999999",
        )
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = mismatched_token

    try:
        command.downgrade(alembic_cfg, "004_text_search_and_extraction")

        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("scoring_config_versions")

        # Missing signing key fails closed
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)
        command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("scoring_config_versions")
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)

    command.upgrade(alembic_cfg, "head")


def test_t17_telemetry_survives_transaction_rollback(alembic_cfg, pg_engine):
    """T-17: Operational telemetry writes to disk even when database transaction rolls back."""
    from eureka.core.migration_ownership import log_migration_telemetry

    test_uid = str(uuid.uuid4())
    log_migration_telemetry("UNIT_TEST_ROLLBACK_PROBE", "005_test", "FAILED", {"probe_id": test_uid}, error="Simulated Error")

    assert TELEMETRY_LOG_PATH.exists()
    with open(TELEMETRY_LOG_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    assert test_uid in content


def test_t18b_init_databases_idempotent(pg_engine):
    """T-18b: init_relational_database runs cleanly to head and is idempotent."""
    init_relational_database(pg_engine)

    with pg_engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
        assert ver == "014_merge_newspaper"

        # Check seeded sources
        src_count = conn.execute(text("SELECT count(*) FROM source_registry;")).scalar()
        assert src_count == 4


def test_t04_corrupted_conflicting_ledger_records(alembic_cfg, pg_engine):
    """T-04: Corrupted / conflicting ledger records with multiple active claims fail closed."""
    command.upgrade(alembic_cfg, "head")
    with pg_engine.connect() as conn:
        # Intentionally inject duplicate active claim for report_entries to simulate ledger corruption
        conn.execute(text("""
            INSERT INTO _alembic_object_ownership (
                schema_name, object_type, parent_object, object_name,
                revision, revision_order, lifecycle_status, preceding_status,
                is_active_claim
            ) VALUES (
                'public', 'table', '', 'report_entries',
                '005_CORRUPTED_CLAIM', 999, 'created', 'unknown',
                true
            );
        """))
        conn.commit()

        claim = get_active_claim(conn, "table", "report_entries")
        assert claim is not None
        assert claim["lifecycle_status"] == "corrupted"

    # Downgrade must fail closed and preserve report_entries
    command.downgrade(alembic_cfg, "004_text_search_and_extraction")
    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        assert inspector.has_table("report_entries")
        # Clean up corrupted row
        conn.execute(text("DELETE FROM _alembic_object_ownership WHERE revision = '005_CORRUPTED_CLAIM';"))
        conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_t07_same_name_incompatible_index(alembic_cfg, pg_engine):
    """T-07: Incompatible index collision (same name, non-GIN access method) aborts upgrade cleanly."""
    command.downgrade(alembic_cfg, "003_meeting_changes_foundation")
    with pg_engine.connect() as conn:
        # Pre-create incompatible btree index ix_clippings_fts
        conn.execute(text("CREATE INDEX ix_clippings_fts ON clippings (id);"))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.upgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Incompatible index" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_clippings_fts;"))
            conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_t09_alembic_version_consistency_on_failure(alembic_cfg, pg_engine):
    """T-09: DDL failure rolls back transaction and preserves alembic_version consistency."""
    command.downgrade(alembic_cfg, "003_meeting_changes_foundation")
    with pg_engine.connect() as conn:
        ver_before = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
        assert ver_before == "003_meeting_changes_foundation"
        # Create incompatible index that will cause 004 upgrade to fail
        conn.execute(text("CREATE INDEX ix_media_events_fts ON media_events (record_id);"))
        conn.commit()

    try:
        with pytest.raises(Exception):
            command.upgrade(alembic_cfg, "004_text_search_and_extraction")

        # Confirm version_num DID NOT advance to 004
        with pg_engine.connect() as conn:
            ver_after = conn.execute(text("SELECT version_num FROM alembic_version;")).scalar()
            assert ver_after == "003_meeting_changes_foundation"
    finally:
        with pg_engine.connect() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_media_events_fts;"))
            conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_t15_incoming_foreign_key_dependency_blocks_downgrade(alembic_cfg, pg_engine):
    """T-15: Incoming foreign key dependency on domain table aborts destructive downgrade."""
    with pg_engine.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.commit()

    command.upgrade(alembic_cfg, "head")
    with pg_engine.connect() as conn:
        # Create an external table with a foreign key referencing divisions
        conn.execute(text("""
            CREATE TABLE custom_external_audit (
                audit_id SERIAL PRIMARY KEY,
                division_code VARCHAR(50) REFERENCES divisions(division_code)
            );
        """))
        conn.commit()

        # Generate a valid token targeting divisions
        token = make_test_auth_token(conn, "004_text_search_and_extraction", ["public.table..divisions"])
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "incoming foreign key dependencies exist" in str(exc_info.value)

        # Confirm divisions was NOT dropped
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("divisions")
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)
        with pg_engine.connect() as conn:
            conn.execute(text("DROP TABLE IF EXISTS custom_external_audit CASCADE;"))
            conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_t16_dependent_view_blocks_column_removal(alembic_cfg, pg_engine):
    """T-16: Dependent view referencing snapshot column blocks column drop on downgrade."""
    command.upgrade(alembic_cfg, "head")
    with pg_engine.connect() as conn:
        # Create a view referencing pillar_score_snapshots.district_id
        conn.execute(text("""
            CREATE VIEW v_custom_district_snapshots AS
            SELECT id, district_id FROM pillar_score_snapshots;
        """))
        conn.commit()

        token = make_test_auth_token(
            conn,
            "004_text_search_and_extraction",
            ["public.column.pillar_score_snapshots.district_id"],
        )
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "dependent views exist" in str(exc_info.value)

        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            cols = {c["name"] for c in inspector.get_columns("pillar_score_snapshots")}
            assert "district_id" in cols
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)
        with pg_engine.connect() as conn:
            conn.execute(text("DROP VIEW IF EXISTS v_custom_district_snapshots CASCADE;"))
            conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_t18_actual_post_crash_reconciliation(pg_engine, tmp_path):
    """T-18: Post-crash reconciliation detects partial/interrupted telemetry and reconciles state."""
    import json
    log_file = tmp_path / "crash_telemetry.jsonl"
    crash_event = {
        "timestamp": "2026-11-03T00:00:00Z",
        "event_type": "MIGRATION_START",
        "revision": "005_harmonize_domain_schema",
        "status": "UPGRADE_STARTED",
        "details": {},
        "error": None,
    }
    with open(log_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(crash_event) + "\n")

    with pg_engine.connect() as conn:
        recon = reconcile_post_crash_state(conn, telemetry_log_path=str(log_file))
        assert recon["reconciled"] is True
        assert recon["divergence_detected"] is True
        assert recon["last_attempted_revision"] == "005_harmonize_domain_schema"


def test_t21_token_replay_rejected(alembic_cfg, pg_engine):
    """T-21: Replaying a single-use token in a subsequent transaction is strictly rejected."""
    command.upgrade(alembic_cfg, "head")
    fixed_nonce = str(uuid.uuid4())
    target_objs = [
        "public.table..extracted_entities",
        "public.table..entity_mentions",
        "public.table..extracted_relations",
        "public.table..extraction_checkpoints",
    ]

    with pg_engine.connect() as conn:
        token = make_test_auth_token(
            conn,
            "003_meeting_changes_foundation",
            target_objs,
            nonce=fixed_nonce,
        )
        os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
        os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        # 1. First downgrade: token consumed
        command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

        # Re-upgrade to head
        command.upgrade(alembic_cfg, "head")

        # 2. Second downgrade with the EXACT SAME token: must be rejected as REPLAY!
        command.downgrade(alembic_cfg, "003_meeting_changes_foundation")

        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            # Replay rejected: tables must be PRESERVED!
            assert inspector.has_table("extracted_entities")
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)

    command.upgrade(alembic_cfg, "head")


# ==============================================================================
# PHASE 2.3D TASK 1: DYNAMIC INDEX RESTORATION ADVERSARIAL TESTS
# ==============================================================================

def test_task1_semicolon_injection_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Semicolon SQL injection in original_definition aborts downgrade and preserves index."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    # Tamper with the ledger record: inject semicolon and multi-statement
    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash); DROP TABLE raw_events;", "unique": false}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        # Verify table and index are completely preserved (fail-closed)
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("raw_events")
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_additional_statement_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Newline multi-statement injection aborts downgrade and preserves index."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash)\\nDROP TABLE raw_events", "unique": false}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert inspector.has_table("raw_events")
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_unexpected_index_name_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Unexpected index name in DDL aborts downgrade and preserves index."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE INDEX ix_evil_imposter ON public.raw_events (source_id, payload_hash)", "unique": false}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_unexpected_table_or_schema_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Unexpected schema or table identity in DDL aborts downgrade and preserves index."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.users (source_id, payload_hash)", "unique": false}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_altered_columns_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Altered indexed columns in DDL aborts downgrade and preserves index."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id)", "unique": false}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_conflicting_unique_definition_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Conflicting UNIQUE definition in original_definition aborts downgrade."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{"indexdef": "CREATE UNIQUE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash)", "unique": true}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_malformed_missing_definition_aborts_downgrade(alembic_cfg, pg_engine):
    """Task 1: Malformed or missing original_definition aborts downgrade."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = '{}'
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """))
        conn.commit()

    try:
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "Index restoration validation failed" in str(exc_info.value)
    finally:
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
            assert "ix_raw_events_source_hash" in indexes

    command.upgrade(alembic_cfg, "head")


def test_task1_valid_original_definition_downgrades_safely(alembic_cfg, pg_engine):
    """Task 1: Structurally valid original definition restores non-unique index cleanly."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    valid_ddl = "CREATE INDEX ix_raw_events_source_hash ON public.raw_events USING btree (source_id, payload_hash)"
    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'modified',
                original_definition = :def
            WHERE object_name = 'ix_raw_events_source_hash' AND is_active_claim = true;
        """), {"def": json.dumps({"indexdef": valid_ddl, "unique": False, "columns": ["source_id", "payload_hash"]})})
        conn.commit()

    # Downgrade must succeed
    command.downgrade(alembic_cfg, "004_text_search_and_extraction")

    with pg_engine.connect() as conn:
        inspector = sa.inspect(conn)
        indexes = {idx["name"]: idx for idx in inspector.get_indexes("raw_events")}
        assert "ix_raw_events_source_hash" in indexes
        assert indexes["ix_raw_events_source_hash"]["unique"] is False
        assert indexes["ix_raw_events_source_hash"]["column_names"] == ["source_id", "payload_hash"]

    command.upgrade(alembic_cfg, "head")


# ==============================================================================
# PHASE 2.3D TASKS 2 & 5: NONCE CONSUMPTION POLICY & CONCURRENCY TESTS
# ==============================================================================

def test_task2_failed_downgrade_burns_nonce_surviving_rollback(alembic_cfg, pg_engine):
    """Task 2: Even a failed downgrade burns its nonce permanently, surviving rollback."""
    command.upgrade(alembic_cfg, "005_harmonize_domain_schema")

    # Ensure snapshot columns are marked as 'created' so destruction authorization is checked
    with pg_engine.connect() as conn:
        conn.execute(sa.text("""
            UPDATE _alembic_object_ownership
            SET lifecycle_status = 'created'
            WHERE object_name IN ('district_id', 'district_name') AND parent_object = 'pillar_score_snapshots';
        """))
        conn.commit()

    # Create a dependent view to force downgrade failure during DDL
    with pg_engine.connect() as conn:
        conn.execute(sa.text("CREATE OR REPLACE VIEW v_task2_fail_test AS SELECT district_id FROM pillar_score_snapshots;"))
        conn.commit()

    fixed_nonce = f"burned_nonce_{uuid.uuid4().hex[:12]}"
    with pg_engine.connect() as conn:
        token = make_test_auth_token(
            conn,
            "004_text_search_and_extraction",
            ["public.column.pillar_score_snapshots.district_id", "public.column.pillar_score_snapshots.district_name"],
            nonce=fixed_nonce,
        )

    os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
    os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        # 1. Downgrade fails due to view dependency!
        with pytest.raises(Exception) as exc_info:
            command.downgrade(alembic_cfg, "004_text_search_and_extraction")
        assert "dependent views exist" in str(exc_info.value)

        # 2. Check nonce: it MUST be present in _alembic_consumed_tokens surviving rollback!
        with pg_engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT nonce, status FROM _alembic_consumed_tokens WHERE nonce = :nonce;"),
                {"nonce": fixed_nonce},
            ).fetchone()
            assert row is not None
            assert row[0] == fixed_nonce

        # 3. Clean up the dependent view
        with pg_engine.connect() as conn:
            conn.execute(sa.text("DROP VIEW IF EXISTS v_task2_fail_test;"))
            conn.commit()

        # 4. Attempt downgrade again with the SAME token: MUST be rejected as burned/replay!
        command.downgrade(alembic_cfg, "004_text_search_and_extraction")

        # Zero-drop default: because token was burned on failed attempt, columns are preserved!
        with pg_engine.connect() as conn:
            inspector = sa.inspect(conn)
            cols = [c["name"] for c in inspector.get_columns("pillar_score_snapshots")]
            assert "district_id" in cols
            assert "district_name" in cols
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)
        with pg_engine.connect() as conn:
            conn.execute(sa.text("DROP VIEW IF EXISTS v_task2_fail_test;"))
            conn.commit()

    command.upgrade(alembic_cfg, "head")


def test_task5_atomic_nonce_reservation_concurrency(pg_engine):
    """Task 5: Concurrency test proving only one session can reserve a given nonce."""
    import threading
    from eureka.core.migration_ownership import _reserve_nonce_atomic

    test_nonce = f"race_nonce_{uuid.uuid4().hex[:12]}"
    results = []

    def attempt(thread_idx):
        with pg_engine.connect() as conn:
            ok, reason = _reserve_nonce_atomic(
                conn=conn,
                nonce=test_nonce,
                current_txid=1000 + thread_idx,
                cluster_id="cluster-race",
                target_revision="004_test",
                authorized_objects=["public.table..t1"],
                signature_hex="sig",
            )
            results.append((thread_idx, ok, reason))

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    successes = [r for r in results if r[1] is True]
    failures = [r for r in results if r[1] is False]

    assert len(successes) == 1, f"Expected exactly 1 successful reservation, got {len(successes)}"
    assert len(failures) == 9, f"Expected exactly 9 rejected reservations, got {len(failures)}"
    assert successes[0][2] == "RESERVED"


def test_task2_process_interruption_rejects_stale_reservation(pg_engine):
    """Task 2: Nonce reserved in a dead/interrupted process cannot be reused by a new process."""
    from eureka.core.migration_ownership import (
        ensure_ledger_tables,
        verify_destruction_authorization,
    )

    dead_txid = 88888888
    stale_nonce = f"stale_nonce_{uuid.uuid4().hex[:12]}"

    with pg_engine.connect() as conn:
        ensure_ledger_tables(conn)
        # Pre-seed reservation committed by dead process
        conn.execute(sa.text("""
            INSERT INTO _alembic_consumed_tokens (
                nonce, transaction_id, cluster_id, target_revision, authorized_objects, signature, status
            ) VALUES (
                :nonce, :txid, :cluster, '004_test', '["public.table..t1"]', 'sig', 'CONSUMED'
            );
        """), {"nonce": stale_nonce, "txid": dead_txid, "cluster": get_cluster_system_identifier(conn)})
        conn.commit()

        # Token created with that same nonce
        token = make_test_auth_token(
            conn,
            "004_test",
            ["public.table..t1"],
            nonce=stale_nonce,
        )

    os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
    os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    try:
        with pg_engine.connect() as conn:
            # Must be rejected because current_txid != dead_txid!
            assert verify_destruction_authorization(conn, "004_test", "public.table..t1") is False
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)


def test_task2_reservation_failure_fails_closed(pg_engine, monkeypatch):
    """Task 2: Database failure during nonce reservation fails closed immediately."""
    from eureka.core.migration_ownership import verify_destruction_authorization

    with pg_engine.connect() as conn:
        token = make_test_auth_token(conn, "004_test", ["public.table..t1"])

    os.environ["EUREKA_DOWNGRADE_SIGNING_KEY"] = TEST_SIGNING_KEY
    os.environ["EUREKA_DOWNGRADE_AUTH_TOKEN"] = token

    # Simulate reservation failure by monkeypatching _reserve_nonce_atomic
    import eureka.core.migration_ownership as mo
    monkeypatch.setattr(mo, "_reserve_nonce_atomic", lambda *args, **kwargs: (False, "SIMULATED_DB_DISCONNECT"))

    try:
        with pg_engine.connect() as conn:
            assert verify_destruction_authorization(conn, "004_test", "public.table..t1") is False
    finally:
        os.environ.pop("EUREKA_DOWNGRADE_AUTH_TOKEN", None)
        os.environ.pop("EUREKA_DOWNGRADE_SIGNING_KEY", None)
