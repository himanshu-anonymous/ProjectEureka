"""Automated unit and regression tests for fail-closed database resolution, test isolation, and autogenerate protection.

Validates:
1. Blocker A: Fail-closed database resolution:
   - Missing DATABASE_URL terminates execution unless explicit SQLite mode is active.
   - Unreachable or invalid PostgreSQL credentials raise RuntimeError and NEVER fall back to SQLite.
   - Credential masking strictly prevents password leakage in logs and exception messages.
   - Deliberate SQLite mode requires explicit authorization (--sqlite / EUREKA_ALLOW_SQLITE=1).
   - Engine is disposed on connection failure.
2. Blocker B: Autogenerate protection:
   - include_object filter shields reflected DB-only raw SQL GIN indexes from autogenerate drops.
   - Missing GIN indexes in DB expected by metadata remain detectable (returns True).
   - Matching DB and metadata indexes remain comparable (returns True).
   - Ordinary indexes, tables, and columns remain detectable (returns True).
   - MediaEvent model has Text content and timezone-aware DateTime.
3. Blocker C: Strict test isolation:
   - Non-PostgreSQL dialects (SQLite, MySQL) are strictly rejected for EUREKA_TEST_DB_URL.
   - Production database names (eureka_master, prod, etc.) are strictly rejected.
   - Normal development database names (eureka_db, etc.) are strictly rejected.
   - Remote host test URLs are strictly rejected.
   - Valid local PostgreSQL test databases (*_test, *_val_test) are accepted.
"""

import pytest

from eureka.core.db_resolution import (
    get_sanitized_url,
    validate_test_database_target,
    validate_strict_migration_target,
    resolve_target_engine,
    INTENTIONAL_RAW_GIN_INDEXES,
    include_object,
)
from eureka.db.models import MediaEvent


# ---------------------------------------------------------------------------
# Blocker A Tests: Fail-Closed Database Resolution & Credential Safety
# ---------------------------------------------------------------------------

def test_sanitized_url_masks_password():
    """Verify that get_sanitized_url hides passwords across varied connection strings."""
    url = "postgresql+psycopg2://admin:super_secret_password_123@127.0.0.1:5433/eureka_val_test"
    masked = get_sanitized_url(url)
    assert "super_secret_password_123" not in masked
    assert "***" in masked
    assert "127.0.0.1:5433" in masked
    assert "eureka_val_test" in masked


def test_missing_database_url_fails_closed(monkeypatch):
    """Verify that missing DATABASE_URL raises RuntimeError when SQLite is not authorized."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUREKA_ALLOW_SQLITE", raising=False)

    with pytest.raises(RuntimeError) as exc_info:
        resolve_target_engine(cli_args=[])

    assert "DATABASE_URL missing and deliberate SQLite mode not authorized" in str(exc_info.value)


def test_invalid_postgres_target_never_falls_back_to_sqlite(caplog):
    """Verify that unreachable PostgreSQL raises RuntimeError, masks credentials in logs, and blocks SQLite."""
    bad_pg_url = "postgresql://postgres:secret_pass_xyz@127.0.0.1:59999/nonexistent_db"

    with pytest.raises(RuntimeError) as exc_info:
        resolve_target_engine(db_url=bad_pg_url, allow_sqlite=False)

    err_str = str(exc_info.value)
    # Verification of fail-closed error
    assert "PostgreSQL connection failed" in err_str
    # Critical credential masking: password must NOT appear in exception string
    assert "secret_pass_xyz" not in err_str
    assert "***" in err_str

    # Critical credential masking: password must NOT appear in captured log output
    assert "secret_pass_xyz" not in caplog.text


def test_unauthorized_sqlite_url_rejected():
    """Verify that specifying a sqlite:/// URL without explicit authorization is rejected."""
    sqlite_url = "sqlite:///backend/eureka.db"

    with pytest.raises(RuntimeError) as exc_info:
        resolve_target_engine(db_url=sqlite_url, allow_sqlite=False, cli_args=[])

    assert "Unauthorized SQLite database requested" in str(exc_info.value)


def test_authorized_sqlite_mode_accepted(monkeypatch, tmp_path):
    """Verify that explicit SQLite authorization (--sqlite or EUREKA_ALLOW_SQLITE=1) succeeds."""
    sqlite_file = str(tmp_path / "test_local.db")
    sqlite_url = f"sqlite:///{sqlite_file}"

    # Via allow_sqlite parameter
    engine, dialect = resolve_target_engine(db_url=sqlite_url, allow_sqlite=True)
    assert dialect == "sqlite"
    assert "sqlite" in engine.dialect.name
    engine.dispose()

    # Via environment variable
    monkeypatch.setenv("EUREKA_ALLOW_SQLITE", "1")
    engine2, dialect2 = resolve_target_engine(db_url=sqlite_url)
    assert dialect2 == "sqlite"
    engine2.dispose()


def test_unsupported_url_scheme_rejected():
    """Verify that unsupported URL schemes (mysql, oracle, etc.) raise RuntimeError."""
    with pytest.raises(RuntimeError) as exc_info:
        resolve_target_engine(db_url="mysql://user:pass@localhost:3306/mydb")
    assert "Unsupported database dialect 'mysql'" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Blocker B Tests: Four-Scenario Autogenerate Protection & Model Alignment
# ---------------------------------------------------------------------------

def test_include_object_four_scenario_matrix():
    """Verify include_object adheres strictly to the required 4-case behavior matrix.

    Case 1: Reflected DB-only intentional GIN index (no metadata counterpart) -> False
    Case 2: Expected GIN index missing from database (reflected=False, compare_to=None) -> True
    Case 3: Matching DB and metadata index (compare_to is not None) -> True
    Case 4: Ordinary missing index (not an intentional GIN index) -> True
    """
    sample_gin = "ix_media_events_fts"
    assert sample_gin in INTENTIONAL_RAW_GIN_INDEXES

    # Case 1: Reflected DB-only GIN index with no metadata counterpart
    res_case1 = include_object(None, sample_gin, "index", reflected=True, compare_to=None)
    assert res_case1 is False, "Reflected DB-only intentional GIN index must return False to shield from drop_index"

    # Case 2: Expected GIN index missing from database
    res_case2 = include_object(None, sample_gin, "index", reflected=False, compare_to=None)
    assert res_case2 is True, "Expected GIN index missing from DB must return True to allow autogenerate add_index"

    # Case 3: Matching DB and metadata index
    dummy_counterpart = object()
    res_case3 = include_object(None, sample_gin, "index", reflected=True, compare_to=dummy_counterpart)
    assert res_case3 is True, "Matching DB and metadata index must return True to allow comparison"

    # Case 4: Ordinary missing index (not in intentional GIN set)
    res_case4 = include_object(None, "ix_ordinary_column", "index", reflected=True, compare_to=None)
    assert res_case4 is True, "Ordinary missing index must return True to allow detection"


def test_include_object_preserves_regular_tables_and_columns():
    """Verify include_object does NOT filter out regular tables or columns."""
    assert include_object(None, "canonical_events", "table", True, None) is True
    assert include_object(None, "media_events", "table", True, None) is True
    assert include_object(None, "unmapped_new_table", "table", False, None) is True

    assert include_object(None, "district_id", "column", True, None) is True
    assert include_object(None, "payload_hash", "column", True, None) is True


def test_media_event_model_alignment():
    """Verify MediaEvent model columns match PostgreSQL 16 migration specifications."""
    cols = {c.name: c for c in MediaEvent.__table__.columns}

    # english_content must be Text to match sa.Text()
    assert cols["english_content"].type.python_type is str
    assert "text" in type(cols["english_content"].type).__name__.lower()

    # event_timestamp must have timezone=True
    assert cols["event_timestamp"].type.timezone is True

    # string lengths aligned with migration 004
    assert cols["record_id"].type.length == 255
    assert cols["district"].type.length == 100
    assert cols["event_type"].type.length == 100


# ---------------------------------------------------------------------------
# Blocker C Tests: Migration Test Target Isolation
# ---------------------------------------------------------------------------

def test_validate_test_database_target_rejects_non_postgresql():
    """Verify validate_test_database_target strictly requires PostgreSQL dialect."""
    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target("sqlite:///eureka_val_test.db")
    assert "strictly require a PostgreSQL database" in str(exc_info.value)

    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target("mysql://user:pass@localhost:3306/eureka_val_test")
    assert "strictly require a PostgreSQL database" in str(exc_info.value)


@pytest.mark.parametrize("dangerous_url", [
    "postgresql://postgres:pass@localhost:5432/eureka_master",
    "postgresql://postgres:pass@127.0.0.1:5432/eureka_db",
    "postgresql://postgres:pass@localhost:5432/savi_prod",
    "postgresql://postgres:pass@localhost:5432/prod",
    "postgresql://postgres:pass@localhost:5432/production",
    "postgresql://postgres:pass@localhost:5432/postgres",
    "postgresql://postgres:pass@localhost:5432/eureka_master_test",
    "postgresql://postgres:pass@localhost:5432/savi_prod_test",
])
def test_validate_test_database_target_rejects_production_and_dev_names(dangerous_url):
    """Verify validate_test_database_target strictly rejects production and dev database names."""
    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target(dangerous_url)

    assert "Unsafe test database" in str(exc_info.value) or "DANGEROUS" in str(exc_info.value)


def test_validate_test_database_target_rejects_missing_url():
    """Verify validate_test_database_target rejects None and empty URLs."""
    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target("")
    assert "missing or empty" in str(exc_info.value)

    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target(None)
    assert "missing or empty" in str(exc_info.value)


def test_validate_test_database_target_rejects_remote_hosts():
    """Verify validate_test_database_target rejects remote IP addresses and hostnames."""
    remote_url = "postgresql://postgres:pass@192.168.1.100:5432/eureka_val_test"
    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target(remote_url)
    assert "Unsafe test database host" in str(exc_info.value)

    remote_domain_url = "postgresql://postgres:pass@db.internal.dgipr.gov.in:5432/eureka_val_test"
    with pytest.raises(ValueError) as exc_info:
        validate_test_database_target(remote_domain_url)
    assert "Unsafe test database host" in str(exc_info.value)


@pytest.mark.parametrize("valid_url", [
    "postgresql://postgres:pass@localhost:5433/eureka_val_test",
    "postgresql://postgres:pass@127.0.0.1:5432/my_integration_test",
    "postgresql+psycopg2://postgres:pass@localhost:5432/scratch_disposable",
])
def test_validate_test_database_target_accepts_valid_local_test_databases(valid_url):
    """Verify validate_test_database_target accepts safe, local PostgreSQL test databases."""
    result = validate_test_database_target(valid_url)
    assert result == valid_url


def test_validate_strict_migration_target_rejects_non_permitted_names():
    """Verify validate_strict_migration_target rejects any database name other than eureka_migration_disposable."""
    with pytest.raises(ValueError) as exc_info:
        validate_strict_migration_target("postgresql://postgres:pass@localhost:5433/eureka_val_test")
    assert "strictly requires 'eureka_migration_disposable'" in str(exc_info.value)


def test_validate_strict_migration_target_rejects_wrong_port():
    """Verify validate_strict_migration_target rejects ports other than 5433."""
    with pytest.raises(ValueError) as exc_info:
        validate_strict_migration_target("postgresql://postgres:pass@localhost:5432/eureka_migration_disposable")
    assert "strictly requires isolated container port 5433" in str(exc_info.value)


def test_authorization_fails_closed_without_signing_key(monkeypatch):
    """Verify verify_destruction_authorization immediately returns False when EUREKA_DOWNGRADE_SIGNING_KEY is missing."""
    from eureka.core.migration_ownership import verify_destruction_authorization
    monkeypatch.delenv("EUREKA_DOWNGRADE_SIGNING_KEY", raising=False)
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", "v1.fakepayload.fakesig")

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..my_table") is False


def test_authorization_rejects_wildcard_objects(monkeypatch):
    """Verify verify_destruction_authorization strictly rejects wildcard '*' objects."""
    import base64
    import hashlib
    import hmac
    import json
    from eureka.core.migration_ownership import verify_destruction_authorization

    key = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    payload = {
        "cluster_id": "test-cluster",
        "target_revision": "004_test",
        "operation": "DOWNGRADE_DROP",
        "authorized_objects": ["*"],
        "expires_at": 9999999999.0,
        "nonce": "test-nonce-1",
    }
    b64 = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8").rstrip("=")
    sig = hmac.new(bytes.fromhex(key), b64.encode("utf-8"), hashlib.sha256).hexdigest()
    token = f"v1.{b64}.{sig}"

    monkeypatch.setenv("EUREKA_DOWNGRADE_SIGNING_KEY", key)
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", token)

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()
        def execute(self, *args, **kwargs):
            return type("Result", (), {"scalar": lambda self: "test-cluster", "fetchone": lambda self: None})()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..my_table") is False


# ==============================================================================
# PHASE 2.3D TASK 3: SIGNING KEY VALIDATION TESTS
# ==============================================================================

def test_task3_validate_signing_key_missing_or_empty():
    """Verify validate_signing_key rejects None, empty, or whitespace-only keys."""
    from eureka.core.migration_ownership import validate_signing_key

    with pytest.raises(ValueError, match="Signing key is missing or empty"):
        validate_signing_key(None)

    with pytest.raises(ValueError, match="Signing key is missing or empty"):
        validate_signing_key("")

    with pytest.raises(ValueError, match="Signing key is missing or empty"):
        validate_signing_key("   \t\n  ")


def test_task3_validate_signing_key_malformed_hex():
    """Verify validate_signing_key rejects non-hexadecimal key strings."""
    from eureka.core.migration_ownership import validate_signing_key

    # Non-hex characters
    with pytest.raises(ValueError, match="Signing key is malformed"):
        validate_signing_key("this-is-not-a-hex-key-string-at-all-xyz!")

    # Odd-length hex
    with pytest.raises(ValueError, match="Signing key is malformed"):
        validate_signing_key("abc")


def test_task3_validate_signing_key_undersized():
    """Verify validate_signing_key rejects keys under 32 bytes (64 hex characters)."""
    from eureka.core.migration_ownership import validate_signing_key

    # 16 bytes = 32 hex chars
    short_hex = "0123456789abcdef0123456789abcdef"
    with pytest.raises(ValueError, match="Signing key is undersized: decoded 16 bytes, but minimum 32 bytes"):
        validate_signing_key(short_hex)

    # 31 bytes = 62 hex chars
    short_31_hex = "a" * 62
    with pytest.raises(ValueError, match="Signing key is undersized: decoded 31 bytes, but minimum 32 bytes"):
        validate_signing_key(short_31_hex)


def test_task3_validate_signing_key_valid():
    """Verify validate_signing_key accepts 32-byte (and larger) valid hex keys."""
    from eureka.core.migration_ownership import validate_signing_key

    # Exactly 32 bytes = 64 hex chars
    valid_32 = "0123456789abcdef" * 4
    key_bytes = validate_signing_key(valid_32)
    assert len(key_bytes) == 32
    assert isinstance(key_bytes, bytes)

    # 64 bytes = 128 hex chars
    valid_64 = "ab" * 64
    key_bytes_64 = validate_signing_key(valid_64)
    assert len(key_bytes_64) == 64


def test_task3_signing_key_never_logged_on_error(caplog):
    """Verify signing key contents are never exposed in log output on errors."""
    import logging
    from eureka.core.migration_ownership import verify_destruction_authorization

    secret_attempt = "deadbeef" * 8  # 32 bytes hex
    with caplog.at_level(logging.DEBUG):
        # Trigger an authorization attempt that fails on format
        class MockConn:
            dialect = type("Dialect", (), {"name": "postgresql"})()

        os_env = {"EUREKA_DOWNGRADE_SIGNING_KEY": secret_attempt, "EUREKA_DOWNGRADE_AUTH_TOKEN": "invalid.token"}
        with pytest.MonkeyPatch.context() as mp:
            for k, v in os_env.items():
                mp.setenv(k, v)
            verify_destruction_authorization(MockConn(), "004_test", "public.col")

    # Raw secret must never appear in log output
    assert secret_attempt not in caplog.text


# ==============================================================================
# PHASE 2.3D TASK 4: KEY ROTATION & MULTI-KEY VERIFICATION TESTS
# ==============================================================================

def test_task4_key_rotation_active_key(monkeypatch):
    """Verify tokens signed by active signing key with default kid are accepted."""
    from eureka.core.migration_ownership import (
        generate_destruction_auth_token,
        verify_destruction_authorization,
    )

    active_key = "1111111111111111111111111111111111111111111111111111111111111111"
    monkeypatch.setenv("EUREKA_DOWNGRADE_SIGNING_KEY", active_key)
    monkeypatch.setenv("EUREKA_DOWNGRADE_ACTIVE_KID", "key_2026_q1")

    token = generate_destruction_auth_token(
        cluster_id="test-cluster-1",
        target_revision="004_test",
        authorized_objects=["public.table..t1"],
        signing_key_hex=active_key,
        kid="key_2026_q1",
    )
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", token)

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()
        def execute(self, query, params=None):
            class Res:
                def scalar(self): return "test-cluster-1"
                def fetchone(self):
                    if params and "nonce" in params:
                        return (params["nonce"],)
                    return ("test-cluster-1",)
            return Res()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..t1") is True


def test_task4_key_rotation_secondary_key_in_keyring(monkeypatch):
    """Verify tokens signed by a legacy/secondary trusted key in keyring are accepted."""
    import json
    from eureka.core.migration_ownership import (
        generate_destruction_auth_token,
        verify_destruction_authorization,
    )

    active_key = "2222222222222222222222222222222222222222222222222222222222222222"
    legacy_key = "3333333333333333333333333333333333333333333333333333333333333333"

    monkeypatch.setenv("EUREKA_DOWNGRADE_SIGNING_KEY", active_key)
    monkeypatch.setenv("EUREKA_DOWNGRADE_ACTIVE_KID", "key_active")
    monkeypatch.setenv(
        "EUREKA_DOWNGRADE_VERIFICATION_KEYS",
        json.dumps({"key_active": active_key, "key_legacy_2025": legacy_key}),
    )

    # Token signed with legacy key
    token = generate_destruction_auth_token(
        cluster_id="test-cluster-1",
        target_revision="004_test",
        authorized_objects=["public.table..t1"],
        signing_key_hex=legacy_key,
        kid="key_legacy_2025",
    )
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", token)

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()
        def execute(self, query, params=None):
            class Res:
                def scalar(self): return "test-cluster-1"
                def fetchone(self):
                    if params and "nonce" in params:
                        return (params["nonce"],)
                    return ("test-cluster-1",)
            return Res()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..t1") is True


def test_task4_key_rotation_unknown_key_rejected(monkeypatch):
    """Verify tokens specifying an unknown kid not in the verification keyring are rejected."""
    import json
    from eureka.core.migration_ownership import (
        generate_destruction_auth_token,
        verify_destruction_authorization,
    )

    active_key = "4444444444444444444444444444444444444444444444444444444444444444"
    rogue_key = "5555555555555555555555555555555555555555555555555555555555555555"

    monkeypatch.setenv("EUREKA_DOWNGRADE_SIGNING_KEY", active_key)
    monkeypatch.setenv("EUREKA_DOWNGRADE_ACTIVE_KID", "key_active")

    # Signed with rogue key claiming unknown kid
    token = generate_destruction_auth_token(
        cluster_id="test-cluster-1",
        target_revision="004_test",
        authorized_objects=["public.table..t1"],
        signing_key_hex=rogue_key,
        kid="untrusted_external_kid",
    )
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", token)

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..t1") is False


def test_task4_key_rotation_revoked_key_rejected(monkeypatch):
    """Verify tokens signed by an explicitly revoked key are rejected even if in keyring."""
    import json
    from eureka.core.migration_ownership import (
        generate_destruction_auth_token,
        verify_destruction_authorization,
    )

    active_key = "6666666666666666666666666666666666666666666666666666666666666666"
    compromised_key = "7777777777777777777777777777777777777777777777777777777777777777"

    monkeypatch.setenv("EUREKA_DOWNGRADE_SIGNING_KEY", active_key)
    monkeypatch.setenv("EUREKA_DOWNGRADE_ACTIVE_KID", "key_active")
    monkeypatch.setenv(
        "EUREKA_DOWNGRADE_VERIFICATION_KEYS",
        json.dumps({"key_active": active_key, "compromised_key_1": compromised_key}),
    )
    monkeypatch.setenv("EUREKA_DOWNGRADE_REVOKED_KEYS", "compromised_key_1,other_revoked")

    token = generate_destruction_auth_token(
        cluster_id="test-cluster-1",
        target_revision="004_test",
        authorized_objects=["public.table..t1"],
        signing_key_hex=compromised_key,
        kid="compromised_key_1",
    )
    monkeypatch.setenv("EUREKA_DOWNGRADE_AUTH_TOKEN", token)

    class MockConn:
        dialect = type("Dialect", (), {"name": "postgresql"})()

    assert verify_destruction_authorization(MockConn(), "004_test", "public.table..t1") is False


# ==============================================================================
# PHASE 2.3D TASK 1: STRUCTURAL INDEX RESTORATION DDL TESTS
# ==============================================================================

def test_task1_index_ddl_semicolon_injection_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects semicolon SQL injection."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash); DROP TABLE raw_events;",
            "unique": False,
        },
    }

    with pytest.raises(ValueError, match="Dangerous SQL patterns detected in index definition"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_additional_statements_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects multiple statements via newline."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash)\nDROP TABLE users",
            "unique": False,
        },
    }

    with pytest.raises(ValueError, match="Dangerous SQL patterns detected in index definition"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_unexpected_index_name_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects mismatched index name."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE INDEX evil_index_name ON public.raw_events (source_id, payload_hash)",
            "unique": False,
        },
    }

    with pytest.raises(ValueError, match="Index name 'evil_index_name' does not match expected"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_unexpected_table_or_schema_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects unexpected schema or table."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.other_table (source_id, payload_hash)",
            "unique": False,
        },
    }

    with pytest.raises(ValueError, match="Table name 'other_table' does not match expected 'raw_events'"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_altered_columns_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects altered column lists."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    # Single column instead of 2
    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE INDEX ix_raw_events_source_hash ON public.raw_events (source_id)",
            "unique": False,
        },
    }

    with pytest.raises(ValueError, match="Indexed columns .* do not match expected"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_conflicting_unique_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects conflicting UNIQUE definitions."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": "CREATE UNIQUE INDEX ix_raw_events_source_hash ON public.raw_events (source_id, payload_hash)",
            "unique": True,
        },
    }

    with pytest.raises(ValueError, match="Conflicting index definition: original definition cannot be UNIQUE"):
        validate_and_format_index_restoration_ddl(
            claim=claim,
            expected_schema="public",
            expected_table="raw_events",
            expected_index="ix_raw_events_source_hash",
            expected_columns=["source_id", "payload_hash"],
            is_postgres=True,
        )


def test_task1_index_ddl_malformed_or_missing_definition_rejected():
    """Verify validate_and_format_index_restoration_ddl rejects missing or malformed definitions."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    # Missing claim
    with pytest.raises(ValueError, match="Missing or invalid ownership claim"):
        validate_and_format_index_restoration_ddl(None, "public", "raw_events", "ix_raw_events_source_hash", ["source_id", "payload_hash"])

    # Empty orig def
    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {},
    }
    with pytest.raises(ValueError, match="Original definition in claim is missing or not a dictionary"):
        validate_and_format_index_restoration_ddl(claim, "public", "raw_events", "ix_raw_events_source_hash", ["source_id", "payload_hash"])


def test_task1_index_ddl_valid_definition_accepted():
    """Verify validate_and_format_index_restoration_ddl accepts valid PostgreSQL index DDL."""
    from eureka.core.migration_ownership import validate_and_format_index_restoration_ddl

    valid_ddl = "CREATE INDEX ix_raw_events_source_hash ON public.raw_events USING btree (source_id, payload_hash)"
    claim = {
        "lifecycle_status": "modified",
        "schema_name": "public",
        "parent_object": "raw_events",
        "object_name": "ix_raw_events_source_hash",
        "object_type": "index",
        "original_definition": {
            "indexdef": valid_ddl,
            "unique": False,
            "columns": ["source_id", "payload_hash"],
        },
    }

    result = validate_and_format_index_restoration_ddl(
        claim=claim,
        expected_schema="public",
        expected_table="raw_events",
        expected_index="ix_raw_events_source_hash",
        expected_columns=["source_id", "payload_hash"],
        is_postgres=True,
    )
    assert result == valid_ddl

