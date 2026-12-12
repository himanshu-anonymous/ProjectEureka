"""Authoritative Database Resolution & Target Validation for Project EUREKA.

Enforces fail-closed database selection:
1. Explicit PostgreSQL Target: Connection failure terminates execution with a non-zero exit code.
2. No Silent Fallback: Missing DATABASE_URL or invalid credentials NEVER fall back to SQLite.
3. Deliberate SQLite: SQLite is only permitted when explicitly requested (EUREKA_ALLOW_SQLITE=1 or --sqlite).
4. Credential Masking: Passwords are never logged in cleartext or returned in error tracebacks.
5. Strict Test Isolation: Validates disposable test database names and rejects production/development targets.
"""

import logging
import os
import sys
from typing import Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

logger = logging.getLogger("eureka.db_resolution")

# Production, staging, and persistent development database names that are FORBIDDEN in tests
DISALLOWED_TEST_DB_NAMES = {
    "eureka_master",
    "eureka_db",
    "eureka",
    "savi",
    "savi_prod",
    "production",
    "prod",
    "staging",
    "postgres",
    "template0",
    "template1",
}

# Permitted test database suffixes
PERMITTED_TEST_DB_SUFFIXES = (
    "_test",
    "_val_test",
    "_disposable",
    "_tmp",
)

# Intentional raw SQL full-text search and trigram GIN indexes created in revision 004
INTENTIONAL_RAW_GIN_INDEXES = {
    "ix_media_events_fts",
    "ix_media_events_trgm",
    "ix_normalized_records_fts",
    "ix_normalized_records_trgm",
    "ix_fact_check_tickets_fts",
    "ix_fact_check_tickets_trgm",
    "ix_clippings_fts",
    "ix_clippings_trgm",
    "ix_transcript_segments_fts",
    "ix_transcript_segments_trgm",
    "ix_tv_clips_fts",
    "ix_tv_clips_trgm",
}

# Internal migration ownership ledger tables and indexes
INTERNAL_LEDGER_TABLES = {
    "_alembic_object_ownership",
    "_alembic_ownership_journal",
    "_alembic_consumed_tokens",
}

INTERNAL_LEDGER_INDEXES = {
    "ix_ownership_lookup",
    "ix_ownership_rev_order",
}


def include_object(object, name, type_, reflected, compare_to):
    """Protects intentional raw SQL GIN indexes and internal ownership ledger tables from autogenerate drops.

    Behavior matrix:
    - Reflected DB-only intentional GIN index (no metadata counterpart): False (shield from drop)
    - Reflected DB-only ownership ledger table / index: False (shield from drop)
    - Expected GIN index missing from database (reflected=False, compare_to=None): True (detectable)
    - Matching DB and metadata index: True (comparable)
    - Ordinary index, table, or column: True (fully detectable)
    """
    if reflected and compare_to is None:
        if type_ == "table" and name in INTERNAL_LEDGER_TABLES:
            return False
        if type_ == "index" and (name in INTENTIONAL_RAW_GIN_INDEXES or name in INTERNAL_LEDGER_INDEXES):
            return False
    return True


def get_sanitized_url(url_str: str) -> str:
    """Returns a sanitized database URL with credentials safely masked."""
    if not url_str:
        return "[unset]"
    try:
        u = make_url(url_str)
        return u.render_as_string(hide_password=True)
    except Exception:
        try:
            parsed = urlparse(url_str)
            netloc = parsed.hostname or "unknown"
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            return f"{parsed.scheme}://***@{netloc}{parsed.path}"
        except Exception:
            return "[unparseable-url]"


def validate_test_database_target(test_url_str: Optional[str]) -> str:
    """Validates that a database URL strictly targets an isolated, disposable PostgreSQL test database.

    Raises ValueError if:
    - URL is missing or empty.
    - URL dialect is not PostgreSQL.
    - Host is not local (localhost, 127.0.0.1, ::1) or container (test-postgres, localhost-postgres).
    - Database name is in DISALLOWED_TEST_DB_NAMES or contains dangerous production roots.
    - Database name does not end with a permitted test suffix (_test, _val_test, _disposable, _tmp).
    """
    if not test_url_str or not test_url_str.strip():
        raise ValueError("EUREKA_TEST_DB_URL is missing or empty. Test database target required.")

    safe_url = get_sanitized_url(test_url_str)
    try:
        u = make_url(test_url_str)
        backend = u.get_backend_name()
    except Exception:
        raise ValueError(f"Malformed test database URL: {safe_url}")

    # 1. Dialect Validation (must strictly be PostgreSQL)
    if backend != "postgresql":
        raise ValueError(
            f"Invalid test database dialect '{backend}' in {safe_url}. "
            "Integration tests strictly require a PostgreSQL database."
        )

    # 2. Host Validation (must be local / allowed container)
    host = (u.host or "").lower()
    allowed_hosts = {"localhost", "127.0.0.1", "::1", "test-postgres", "localhost-postgres"}
    if host not in allowed_hosts:
        raise ValueError(
            f"Unsafe test database host '{host}'. Integration tests must target localhost (got: {host})."
        )

    # 3. Database Name Validation
    db_name = (u.database or "").strip().lower()
    if not db_name:
        raise ValueError("Test database URL must specify a database name.")

    if db_name in DISALLOWED_TEST_DB_NAMES:
        raise ValueError(
            f"DANGEROUS: Target database '{db_name}' is a persistent or production database name. "
            f"Integration tests cannot execute against '{db_name}'."
        )

    # Reject production roots even if suffixed (e.g. eureka_master_test, savi_prod_test)
    for forbidden_root in ("eureka_master", "savi_prod", "production", "prod_"):
        if forbidden_root in db_name:
            raise ValueError(
                f"DANGEROUS: Target database '{db_name}' contains production identifier '{forbidden_root}'. "
                "Integration tests cannot execute against production-named databases."
            )

    if not db_name.endswith(PERMITTED_TEST_DB_SUFFIXES):
        raise ValueError(
            f"Unsafe test database name '{db_name}'. "
            f"Test database name must end with one of {PERMITTED_TEST_DB_SUFFIXES} (e.g. 'eureka_val_test')."
        )

    return test_url_str


def validate_strict_migration_target(test_url_str: Optional[str]) -> str:
    """Strict Phase 2.3B test target validation.

    Enforces that the ONLY permitted test target for migration testing is:
    - Exact database name: 'eureka_migration_disposable'
    - Host: Localhost ('localhost', '127.0.0.1', '::1', or 'localhost-postgres')
    - Port: Exactly 5433
    - PostgreSQL Server: Major version 16 (verified live via SQL query)

    Rejects all other databases, ports, and hosts immediately.
    """
    base_url = validate_test_database_target(test_url_str)

    u = make_url(base_url)
    db_name = (u.database or "").strip().lower()
    port = u.port or 5432
    host = (u.host or "").lower()

    if db_name != "eureka_migration_disposable":
        raise ValueError(
            f"STRICT TARGET VIOLATION: Database name '{db_name}' is not permitted. "
            "Phase 2.3B strictly requires 'eureka_migration_disposable'."
        )

    if host not in {"localhost", "127.0.0.1", "::1", "localhost-postgres"}:
        raise ValueError(
            f"STRICT TARGET VIOLATION: Host '{host}' is not localhost. "
            "Phase 2.3B strictly requires localhost."
        )

    if port != 5433:
        raise ValueError(
            f"STRICT TARGET VIOLATION: Port '{port}' is not permitted. "
            "Phase 2.3B strictly requires isolated container port 5433."
        )

    # Live connection PostgreSQL major version 16 check
    engine = None
    try:
        engine = create_engine(base_url)
        with engine.connect() as conn:
            ver_num = conn.execute(text("SHOW server_version_num;")).scalar()
            int_ver = int(ver_num)
            if int_ver < 160000 or int_ver >= 170000:
                raise ValueError(
                    f"STRICT TARGET VIOLATION: PostgreSQL version num {int_ver} is not version 16. "
                    "Phase 2.3B strictly requires PostgreSQL 16."
                )
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError(f"STRICT TARGET VIOLATION: Failed connecting to verify PostgreSQL 16: {exc}")
    finally:
        if engine is not None:
            engine.dispose()

    return base_url


def resolve_target_engine(
    db_url: Optional[str] = None,
    allow_sqlite: Optional[bool] = None,
    sqlite_path: Optional[str] = None,
    cli_args: Optional[list] = None,
) -> Tuple[Engine, str]:
    """Resolves target database engine adhering strictly to fail-closed configuration.

    Rules:
    - Dialect is parsed via SQLAlchemy make_url (not raw substring matching).
    - If PostgreSQL is configured, connection failure terminates execution with sys.exit(1).
    - Missing DATABASE_URL does not select SQLite unless allow_sqlite is explicitly True.
    - SQLite requires deliberate authorization (EUREKA_ALLOW_SQLITE=1 or --sqlite).
    - Never falls back to SQLite on PostgreSQL unreachable or credential failure.
    - Passwords and raw driver exceptions are never leaked in logs or error messages.

    Returns:
        Tuple[Engine, str]: (engine, "postgres" | "sqlite")
    """
    args = cli_args if cli_args is not None else sys.argv
    cli_sqlite = "--sqlite" in args

    env_allow = os.environ.get("EUREKA_ALLOW_SQLITE", "").strip().lower() in ("1", "true", "yes")
    is_sqlite_authorized = bool(allow_sqlite or env_allow or cli_sqlite)
    environments = {
        (os.environ.get(name) or "").strip().lower()
        for name in ("APP_ENV", "ENVIRONMENT")
    }
    protected_environment = next(
        (environment for environment in environments if environment in ("production", "prod", "staging")),
        None,
    )
    if protected_environment and is_sqlite_authorized:
        raise RuntimeError(f"SQLite initialization is prohibited in the '{protected_environment}' environment.")

    target_url = db_url if db_url is not None else os.environ.get("DATABASE_URL")

    # Missing DATABASE_URL
    if not target_url:
        if is_sqlite_authorized:
            default_sqlite = sqlite_path or os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", "..", "eureka.db")
            )
            logger.warning("DATABASE_URL not configured. Explicit SQLite mode active (--sqlite / EUREKA_ALLOW_SQLITE=1).")
            logger.warning("Target: sqlite:///%s", default_sqlite)
            engine = create_engine(f"sqlite:///{default_sqlite}")
            return engine, "sqlite"
        else:
            logger.error("FATAL: DATABASE_URL is not set and explicit SQLite mode is not authorized.")
            logger.error("To target PostgreSQL: set DATABASE_URL (e.g. postgresql://user:pass@host:port/database).")
            logger.error("For local SQLite development: pass --sqlite or set EUREKA_ALLOW_SQLITE=1.")
            raise RuntimeError("DATABASE_URL missing and deliberate SQLite mode not authorized.")

    safe_url = get_sanitized_url(target_url)
    try:
        u = make_url(target_url)
        backend = u.get_backend_name()
    except Exception:
        logger.error("FATAL: Malformed database URL: %s", safe_url)
        raise RuntimeError(f"Malformed database URL: {safe_url}")

    # 1. PostgreSQL explicitly configured
    if backend == "postgresql":
        logger.info("Connecting to authoritative PostgreSQL target: %s", safe_url)
        engine = None
        try:
            engine = create_engine(target_url, pool_pre_ping=True)
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            logger.info("--> [OK] Connected to live PostgreSQL cluster (dialect=postgres).")
            return engine, "postgres"
        except Exception as exc:
            if engine is not None:
                engine.dispose()
            err_type = type(exc).__name__
            logger.error(
                "FATAL: Failed to connect to configured PostgreSQL database at %s (error_type=%s).",
                safe_url,
                err_type,
            )
            logger.error("Aborting execution. Unintended SQLite fallback is strictly blocked by fail-closed policy.")
            raise RuntimeError(f"PostgreSQL connection failed to {safe_url} (error_type={err_type}).") from None

    # 2. SQLite explicitly configured via URL
    if backend == "sqlite":
        if not is_sqlite_authorized:
            logger.error("FATAL: SQLite URL '%s' provided without explicit authorization.", safe_url)
            logger.error("To permit SQLite for local development, pass --sqlite or set EUREKA_ALLOW_SQLITE=1.")
            raise RuntimeError(f"Unauthorized SQLite database requested: {safe_url}")
        logger.warning("--> Deliberate local SQLite development target active: %s", safe_url)
        engine = create_engine(target_url)
        return engine, "sqlite"

    # 3. Unsupported dialect
    logger.error("FATAL: Unsupported database dialect '%s' in URL: %s", backend, safe_url)
    raise RuntimeError(f"Unsupported database dialect '{backend}' in URL: {safe_url}")
