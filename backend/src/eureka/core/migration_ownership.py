"""Project EUREKA: In-Database Migration Ownership Ledger & Provenance Framework.

Implements EUREKA-DESIGN-2026-004:
1. Non-circular idempotent ledger initialization (ensure_ledger_tables).
2. Multi-claim revision precedence model for object lifecycle chains.
3. Decoupled transactional journal (_alembic_ownership_journal) and durable telemetry.
4. Fail-closed provenance resolution and structural definition serialization.
5. Strict authorization verification for destructive downgrade operations.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Set

import sqlalchemy as sa
from sqlalchemy import text

logger = logging.getLogger("eureka.core.migration_ownership")

# Telemetry log file path
TELEMETRY_LOG_DIR = Path(__file__).resolve().parent.parent.parent.parent / "logs"
TELEMETRY_LOG_PATH = TELEMETRY_LOG_DIR / "migration_telemetry.jsonl"


def log_migration_telemetry(
    event_type: str,
    revision: str,
    status: str,
    details: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
) -> None:
    """Writes durable operational telemetry outside the database transaction.
    
    Survives database transaction rollback.
    """
    try:
        TELEMETRY_LOG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "revision": revision,
            "status": status,
            "details": details or {},
            "error": error,
        }
        with open(TELEMETRY_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, default=str) + "\n")
    except Exception as exc:
        logger.warning("Failed writing migration telemetry: %s", exc)


def ensure_ledger_tables(conn) -> None:
    """Idempotently creates _alembic_object_ownership and _alembic_ownership_journal.
    
    Safe to call in any migration upgrade or downgrade inside the active transaction.
    """
    is_postgres = "postgres" in conn.dialect.name.lower()
    json_type = "JSONB" if is_postgres else "TEXT"
    tz_type = "TIMESTAMPTZ" if is_postgres else "DATETIME"
    serial_pk = "BIGSERIAL PRIMARY KEY" if is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"

    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS _alembic_object_ownership (
            schema_name VARCHAR(64) NOT NULL DEFAULT 'public',
            object_type VARCHAR(32) NOT NULL,
            parent_object VARCHAR(100) NOT NULL DEFAULT '',
            object_name VARCHAR(100) NOT NULL,
            revision VARCHAR(64) NOT NULL,
            revision_order INT NOT NULL,
            lifecycle_status VARCHAR(32) NOT NULL,
            preceding_status VARCHAR(32),
            original_definition {json_type},
            applied_definition {json_type},
            is_active_claim BOOLEAN NOT NULL DEFAULT true,
            claimed_at {tz_type} NOT NULL DEFAULT now(),
            PRIMARY KEY (schema_name, object_type, parent_object, object_name, revision)
        );
    """))

    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS _alembic_ownership_journal (
            journal_id {serial_pk},
            event_timestamp {tz_type} NOT NULL DEFAULT now(),
            action VARCHAR(32) NOT NULL,
            revision VARCHAR(64) NOT NULL,
            schema_name VARCHAR(64) NOT NULL,
            object_type VARCHAR(32) NOT NULL,
            parent_object VARCHAR(100) NOT NULL,
            object_name VARCHAR(100) NOT NULL,
            lifecycle_status VARCHAR(32) NOT NULL,
            metadata {json_type},
            authorized_by VARCHAR(100) NOT NULL DEFAULT 'alembic_migration'
        );
    """))

    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS _alembic_consumed_tokens (
            nonce VARCHAR(64) PRIMARY KEY,
            transaction_id BIGINT NOT NULL,
            consumed_at {tz_type} NOT NULL DEFAULT now(),
            cluster_id VARCHAR(64) NOT NULL,
            target_revision VARCHAR(64) NOT NULL,
            authorized_objects TEXT NOT NULL,
            signature VARCHAR(128) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'CONSUMED'
        );
    """))

    if is_postgres:
        # Check column existence before ALTER TABLE to avoid acquiring ACCESS EXCLUSIVE lock on existing table
        has_status = conn.execute(text("""
            SELECT 1 FROM information_schema.columns 
            WHERE table_name = '_alembic_consumed_tokens' AND column_name = 'status';
        """)).scalar()
        if not has_status:
            conn.execute(text("ALTER TABLE _alembic_consumed_tokens ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'CONSUMED';"))

        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_ownership_lookup 
            ON _alembic_object_ownership (schema_name, object_type, parent_object, object_name, is_active_claim);
            CREATE INDEX IF NOT EXISTS ix_ownership_rev_order 
            ON _alembic_object_ownership (revision_order DESC);
        """))


def record_ownership_claim(
    conn,
    revision: str,
    revision_order: int,
    object_type: str,
    object_name: str,
    lifecycle_status: str,
    parent_object: str = "",
    schema_name: str = "public",
    preceding_status: Optional[str] = None,
    original_definition: Optional[Dict[str, Any]] = None,
    applied_definition: Optional[Dict[str, Any]] = None,
) -> None:
    """Records an ownership claim in _alembic_object_ownership and logs to journal.
    
    Deactivates any existing active claim for the same object, preserving historical claims.
    """
    ensure_ledger_tables(conn)

    # 1. Deactivate prior active claims for this exact object
    conn.execute(
        text("""
            UPDATE _alembic_object_ownership
            SET is_active_claim = false
            WHERE schema_name = :schema
              AND object_type = :type
              AND parent_object = :parent
              AND object_name = :name
              AND is_active_claim = true
        """),
        {"schema": schema_name, "type": object_type, "parent": parent_object, "name": object_name},
    )

    orig_json = json.dumps(original_definition) if original_definition is not None else None
    appl_json = json.dumps(applied_definition) if applied_definition is not None else None

    # 2. Insert or replace claim for this revision
    conn.execute(
        text("""
            INSERT INTO _alembic_object_ownership (
                schema_name, object_type, parent_object, object_name,
                revision, revision_order, lifecycle_status, preceding_status,
                original_definition, applied_definition, is_active_claim, claimed_at
            ) VALUES (
                :schema, :type, :parent, :name,
                :rev, :rev_order, :status, :prec_status,
                :orig_def, :appl_def, true, now()
            )
            ON CONFLICT (schema_name, object_type, parent_object, object_name, revision)
            DO UPDATE SET
                revision_order = EXCLUDED.revision_order,
                lifecycle_status = EXCLUDED.lifecycle_status,
                preceding_status = EXCLUDED.preceding_status,
                original_definition = EXCLUDED.original_definition,
                applied_definition = EXCLUDED.applied_definition,
                is_active_claim = true,
                claimed_at = now()
        """),
        {
            "schema": schema_name,
            "type": object_type,
            "parent": parent_object,
            "name": object_name,
            "rev": revision,
            "rev_order": revision_order,
            "status": lifecycle_status,
            "prec_status": preceding_status,
            "orig_def": orig_json,
            "appl_def": appl_json,
        },
    )

    # 3. Log to committed journal
    conn.execute(
        text("""
            INSERT INTO _alembic_ownership_journal (
                action, revision, schema_name, object_type, parent_object,
                object_name, lifecycle_status, metadata, authorized_by
            ) VALUES (
                'UPGRADE_CLAIM', :rev, :schema, :type, :parent,
                :name, :status, :meta, 'alembic_upgrade'
            )
        """),
        {
            "rev": revision,
            "schema": schema_name,
            "type": object_type,
            "parent": parent_object,
            "name": object_name,
            "status": lifecycle_status,
            "meta": json.dumps({"action": "UPGRADE_CLAIM", "applied": applied_definition}),
        },
    )


def get_active_claim(
    conn,
    object_type: str,
    object_name: str,
    parent_object: str = "",
    schema_name: str = "public",
) -> Optional[Dict[str, Any]]:
    """Retrieves the active claim for an object, if one exists.
    
    Detects corrupted / conflicting active claims and fails closed.
    """
    ensure_ledger_tables(conn)
    rows = conn.execute(
        text("""
            SELECT schema_name, object_type, parent_object, object_name,
                   revision, revision_order, lifecycle_status, preceding_status,
                   original_definition, applied_definition, is_active_claim, claimed_at
            FROM _alembic_object_ownership
            WHERE schema_name = :schema
              AND object_type = :type
              AND parent_object = :parent
              AND object_name = :name
              AND is_active_claim = true
        """),
        {"schema": schema_name, "type": object_type, "parent": parent_object, "name": object_name},
    ).fetchall()

    if not rows:
        return None

    if len(rows) > 1:
        logger.error(
            "[CORRUPTED_LEDGER] Multiple active claims (%d) detected for %s.%s.%s. Fails closed.",
            len(rows), object_type, parent_object, object_name,
        )
        return {
            "schema_name": schema_name,
            "object_type": object_type,
            "parent_object": parent_object,
            "object_name": object_name,
            "revision": "CORRUPTED",
            "revision_order": -1,
            "lifecycle_status": "corrupted",
            "preceding_status": None,
            "original_definition": None,
            "applied_definition": None,
            "is_active_claim": True,
            "claimed_at": None,
        }

    row = rows[0]
    orig_def = row[8]
    if isinstance(orig_def, str):
        try:
            orig_def = json.loads(orig_def)
        except Exception:
            pass

    appl_def = row[9]
    if isinstance(appl_def, str):
        try:
            appl_def = json.loads(appl_def)
        except Exception:
            pass

    return {
        "schema_name": row[0],
        "object_type": row[1],
        "parent_object": row[2],
        "object_name": row[3],
        "revision": row[4],
        "revision_order": row[5],
        "lifecycle_status": row[6],
        "preceding_status": row[7],
        "original_definition": orig_def,
        "applied_definition": appl_def,
        "is_active_claim": row[10],
        "claimed_at": row[11],
    }


def get_claims_for_revision(conn, revision: str) -> List[Dict[str, Any]]:
    """Retrieves all claims registered by a specific revision."""
    ensure_ledger_tables(conn)
    rows = conn.execute(
        text("""
            SELECT schema_name, object_type, parent_object, object_name,
                   revision, revision_order, lifecycle_status, preceding_status,
                   original_definition, applied_definition, is_active_claim, claimed_at
            FROM _alembic_object_ownership
            WHERE revision = :rev
            ORDER BY revision_order DESC
        """),
        {"rev": revision},
    ).fetchall()

    results = []
    for row in rows:
        orig_def = row[8]
        if isinstance(orig_def, str):
            try:
                orig_def = json.loads(orig_def)
            except Exception:
                pass
        results.append({
            "schema_name": row[0],
            "object_type": row[1],
            "parent_object": row[2],
            "object_name": row[3],
            "revision": row[4],
            "revision_order": row[5],
            "lifecycle_status": row[6],
            "preceding_status": row[7],
            "original_definition": orig_def,
            "applied_definition": row[9],
            "is_active_claim": row[10],
            "claimed_at": row[11],
        })
    return results


def revert_ownership_claim(
    conn,
    revision: str,
    object_type: str,
    object_name: str,
    action_taken: str,
    parent_object: str = "",
    schema_name: str = "public",
) -> None:
    """Removes a revision's claim upon downgrade and reactivates prior claims if present."""
    ensure_ledger_tables(conn)

    # 1. Fetch the claim being removed
    current_claim = conn.execute(
        text("""
            SELECT lifecycle_status, revision_order, original_definition
            FROM _alembic_object_ownership
            WHERE schema_name = :schema
              AND object_type = :type
              AND parent_object = :parent
              AND object_name = :name
              AND revision = :rev
        """),
        {"schema": schema_name, "type": object_type, "parent": parent_object, "name": object_name, "rev": revision},
    ).fetchone()

    status = current_claim[0] if current_claim else "unknown"

    # 2. Delete the revision's claim
    conn.execute(
        text("""
            DELETE FROM _alembic_object_ownership
            WHERE schema_name = :schema
              AND object_type = :type
              AND parent_object = :parent
              AND object_name = :name
              AND revision = :rev
        """),
        {"schema": schema_name, "type": object_type, "parent": parent_object, "name": object_name, "rev": revision},
    )

    # 3. Re-activate preceding claim if one exists
    conn.execute(
        text("""
            UPDATE _alembic_object_ownership
            SET is_active_claim = true
            WHERE schema_name = :schema
              AND object_type = :type
              AND parent_object = :parent
              AND object_name = :name
              AND revision_order = (
                  SELECT max(revision_order)
                  FROM _alembic_object_ownership
                  WHERE schema_name = :schema
                    AND object_type = :type
                    AND parent_object = :parent
                    AND object_name = :name
              )
        """),
        {"schema": schema_name, "type": object_type, "parent": parent_object, "name": object_name},
    )

    # 4. Log to committed journal
    conn.execute(
        text("""
            INSERT INTO _alembic_ownership_journal (
                action, revision, schema_name, object_type, parent_object,
                object_name, lifecycle_status, metadata, authorized_by
            ) VALUES (
                :action, :rev, :schema, :type, :parent,
                :name, :status, :meta, 'alembic_downgrade'
            )
        """),
        {
            "action": action_taken,
            "rev": revision,
            "schema": schema_name,
            "type": object_type,
            "parent": parent_object,
            "name": object_name,
            "status": status,
            "meta": json.dumps({"action": action_taken, "downgraded_revision": revision}),
        },
    )


def inspect_index_definition(conn, schema_name: str, table_name: str, index_name: str) -> Optional[Dict[str, Any]]:
    """Extracts complete structural definition of an index from PostgreSQL catalogs."""
    if "postgres" not in conn.dialect.name.lower():
        return None

    query = text("""
        SELECT i.relname AS index_name,
               t.relname AS table_name,
               am.amname AS access_method,
               idx.indisunique AS is_unique,
               pg_get_indexdef(idx.indexrelid) AS indexdef
        FROM pg_index idx
        JOIN pg_class i ON i.oid = idx.indexrelid
        JOIN pg_class t ON t.oid = idx.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN pg_am am ON am.oid = i.relam
        WHERE n.nspname = :schema
          AND t.relname = :table
          AND i.relname = :index
    """)
    row = conn.execute(query, {"schema": schema_name, "table": table_name, "index": index_name}).fetchone()
    if not row:
        return None

    return {
        "index_name": row[0],
        "table_name": row[1],
        "access_method": row[2],
        "is_unique": bool(row[3]),
        "indexdef": row[4],
    }


def check_incoming_dependencies(conn, schema_name: str, table_name: str) -> List[str]:
    """Inspects PostgreSQL catalogs for incoming foreign keys or views referencing table."""
    if "postgres" not in conn.dialect.name.lower():
        return []

    # 1. Foreign key constraints
    fk_query = text("""
        SELECT conrel.relname || '.' || con.conname AS dependent_fk
        FROM pg_constraint con
        JOIN pg_class conrel ON conrel.oid = con.conrelid
        JOIN pg_class confrel ON confrel.oid = con.confrelid
        JOIN pg_namespace n ON n.oid = confrel.relnamespace
        WHERE n.nspname = :schema
          AND confrel.relname = :table
          AND conrel.relname != :table
    """)
    fk_rows = conn.execute(fk_query, {"schema": schema_name, "table": table_name}).fetchall()
    deps = [r[0] for r in fk_rows]

    # 2. Dependent views / materialized views
    view_query = text("""
        SELECT DISTINCT v.relname AS dependent_view
        FROM pg_depend d
        JOIN pg_rewrite r ON r.oid = d.objid
        JOIN pg_class v ON v.oid = r.ev_class
        JOIN pg_class t ON t.oid = d.refobjid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = :schema
          AND t.relname = :table
          AND v.relkind IN ('v', 'm')
          AND v.relname != :table
    """)
    view_rows = conn.execute(view_query, {"schema": schema_name, "table": table_name}).fetchall()
    deps.extend([f"view:{r[0]}" for r in view_rows])
    return deps


def check_column_dependencies(conn, schema_name: str, table_name: str, column_name: str) -> List[str]:
    """Inspects PostgreSQL catalogs for views or materialized views referencing a specific table column."""
    if "postgres" not in conn.dialect.name.lower():
        return []

    view_col_query = text("""
        SELECT DISTINCT v.relname AS dependent_view
        FROM pg_depend d
        JOIN pg_rewrite r ON r.oid = d.objid
        JOIN pg_class v ON v.oid = r.ev_class
        JOIN pg_class t ON t.oid = d.refobjid
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = d.refobjsubid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = :schema
          AND t.relname = :table
          AND a.attname = :column
          AND v.relkind IN ('v', 'm')
    """)
    view_rows = conn.execute(view_col_query, {"schema": schema_name, "table": table_name, "column": column_name}).fetchall()
    return [f"view:{r[0]}" for r in view_rows]


def get_cluster_system_identifier(conn) -> str:
    """Retrieves PostgreSQL cluster system_identifier for authorization binding."""
    if "postgres" not in conn.dialect.name.lower():
        return "non-postgres-cluster"
    try:
        val = conn.execute(text("SELECT system_identifier FROM pg_control_system();")).scalar()
        return str(val)
    except Exception:
        return "unknown-system-id"


def validate_signing_key(key_str: Optional[str]) -> bytes:
    """Validates and decodes cryptographic signing key material.

    Requirements (Phase 2.3D Task 3):
    1. Key representation: Exact hexadecimal-encoded string.
    2. Validates decoded bytes, not arbitrary string length.
    3. Minimum size: 32 bytes (256 bits).
    4. Rejects missing, empty, malformed, or undersized keys.
    5. Never logs or exposes raw key material.
    """
    if not key_str or not isinstance(key_str, str) or not key_str.strip():
        raise ValueError("Signing key is missing or empty")

    cleaned = key_str.strip()
    try:
        key_bytes = bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError("Signing key is malformed (must be a valid hexadecimal string)") from exc

    if len(key_bytes) < 32:
        raise ValueError(
            f"Signing key is undersized: decoded {len(key_bytes)} bytes, but minimum 32 bytes (256 bits) required"
        )

    return key_bytes


def get_trusted_verification_keys() -> Tuple[Dict[str, bytes], Set[str], str]:
    """Retrieves and validates the trusted keyring, revoked keys, and active key ID.

    Key Rotation Architecture (Phase 2.3D Task 4):
    1. Active signing key: EUREKA_DOWNGRADE_SIGNING_KEY (hex-encoded, >= 32 bytes).
    2. Active Key ID: EUREKA_DOWNGRADE_ACTIVE_KID (default: 'active_key').
    3. Trusted Verification Keyring: EUREKA_DOWNGRADE_VERIFICATION_KEYS (JSON dict of kid -> hex_key).
       If omitted, automatically defaults to {active_kid: active_key}.
       All keys in keyring are validated for hex encoding and >= 32 bytes.
    4. Revocation Registry: EUREKA_DOWNGRADE_REVOKED_KEYS (comma-separated list of revoked kids).
       Any token presenting a revoked kid is immediately rejected.
    """
    active_key_str = os.getenv("EUREKA_DOWNGRADE_SIGNING_KEY")
    active_kid = os.getenv("EUREKA_DOWNGRADE_ACTIVE_KID", "active_key")

    trusted_keys: Dict[str, bytes] = {}
    if active_key_str and active_key_str.strip():
        try:
            trusted_keys[active_kid] = validate_signing_key(active_key_str)
        except Exception:
            pass  # Caught if active key is accessed

    # Parse verification keyring if provided
    keyring_env = os.getenv("EUREKA_DOWNGRADE_VERIFICATION_KEYS")
    if keyring_env and keyring_env.strip():
        try:
            keyring_dict = json.loads(keyring_env.strip())
            if isinstance(keyring_dict, dict):
                for kid, k_hex in keyring_dict.items():
                    try:
                        trusted_keys[str(kid)] = validate_signing_key(k_hex)
                    except Exception as k_err:
                        logger.warning("[KEYRING_INVALID_KEY] Key ID '%s' invalid: %s", kid, k_err)
        except Exception as exc:
            logger.warning("[KEYRING_PARSE_FAILED] Failed to parse EUREKA_DOWNGRADE_VERIFICATION_KEYS: %s", exc)

    # Parse revoked keys
    revoked_env = os.getenv("EUREKA_DOWNGRADE_REVOKED_KEYS", "")
    revoked_kids = {k.strip() for k in revoked_env.split(",") if k.strip()}

    return trusted_keys, revoked_kids, active_kid


def generate_destruction_auth_token(
    cluster_id: str,
    target_revision: str,
    authorized_objects: List[str],
    signing_key_hex: str,
    kid: Optional[str] = None,
    expires_in: int = 3600,
    nonce: Optional[str] = None,
) -> str:
    """Generates an authenticated HMAC-SHA256 destruction authorization token.

    Supports optional key ID (kid) envelope for key rotation.
    """
    key_bytes = validate_signing_key(signing_key_hex)
    if nonce is None:
        nonce = secrets.token_hex(16)

    payload_dict: Dict[str, Any] = {
        "cluster_id": str(cluster_id),
        "target_revision": target_revision,
        "operation": "DOWNGRADE_DROP",
        "authorized_objects": authorized_objects if isinstance(authorized_objects, list) else [authorized_objects],
        "expires_at": time.time() + expires_in,
        "nonce": nonce,
    }
    if kid:
        payload_dict["kid"] = kid

    payload_json = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode("utf-8")).decode("utf-8").rstrip("=")
    sig_hex = hmac.new(key_bytes, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
    header = f"v1:{kid}" if kid else "v1"
    return f"{header}.{payload_b64}.{sig_hex}"


def validate_and_format_index_restoration_ddl(
    claim: Optional[Dict[str, Any]],
    expected_schema: str,
    expected_table: str,
    expected_index: str,
    expected_columns: List[str],
    is_postgres: bool = True,
) -> str:
    """Structurally validates an index restoration definition from the ownership ledger.

    Fail-closed policy (Phase 2.3D Task 1):
    1. Ownership claim must be active and unambiguous.
    2. Identity must strictly match expected schema, table, and index name.
    3. DDL must be structurally validated against SQL injection (no semicolons, comments, or extra statements).
    4. Access method must be btree (or standard index method).
    5. Indexed columns must strictly match expected_columns in order.
    6. Index must NOT be UNIQUE (as the pre-005 index was non-unique).
    7. Never executes unvalidated SQL.
    """
    if not claim or not isinstance(claim, dict):
        raise ValueError("Missing or invalid ownership claim for index restoration")

    if claim.get("lifecycle_status") not in ("modified", "created"):
        raise ValueError(
            f"Ownership claim lifecycle_status '{claim.get('lifecycle_status')}' is not eligible for restoration"
        )

    if claim.get("schema_name", "public") != expected_schema:
        raise ValueError(f"Schema mismatch: expected '{expected_schema}', got '{claim.get('schema_name')}'")

    if claim.get("parent_object") != expected_table:
        raise ValueError(f"Table mismatch: expected '{expected_table}', got '{claim.get('parent_object')}'")

    if claim.get("object_name") != expected_index:
        raise ValueError(f"Index name mismatch: expected '{expected_index}', got '{claim.get('object_name')}'")

    if claim.get("object_type") != "index":
        raise ValueError(f"Object type mismatch: expected 'index', got '{claim.get('object_type')}'")

    orig_def = claim.get("original_definition")
    if not orig_def or not isinstance(orig_def, dict):
        raise ValueError("Original definition in claim is missing or not a dictionary")

    # If non-unique index was modified, the original must have unique == False
    if orig_def.get("unique") is True:
        raise ValueError("Conflicting index definition: original definition cannot be UNIQUE for non-unique revert")

    if is_postgres and "indexdef" in orig_def:
        raw_ddl = orig_def["indexdef"]
        if not isinstance(raw_ddl, str) or not raw_ddl.strip():
            raise ValueError("indexdef in original_definition must be a non-empty string")

        raw_ddl = raw_ddl.strip()

        # Reject any semicolon, comment markers, or newline multi-statements
        if ";" in raw_ddl or "--" in raw_ddl or "/*" in raw_ddl or "\n" in raw_ddl or "\r" in raw_ddl:
            raise ValueError("Dangerous SQL patterns detected in index definition (semicolons, comments, or newlines)")

        # Structural regex matching standard PostgreSQL index definition
        pattern = re.compile(
            r'^\s*CREATE\s+INDEX\s+(IF\s+NOT\s+EXISTS\s+)?(?:([a-zA-Z0-9_]+)\.)?([a-zA-Z0-9_]+)\s+ON\s+(?:([a-zA-Z0-9_]+)\.)?([a-zA-Z0-9_]+)(?:\s+USING\s+([a-zA-Z0-9_]+))?\s*\(([^)]+)\)\s*$',
            re.IGNORECASE,
        )
        match = pattern.match(raw_ddl)
        if not match:
            raise ValueError(f"Index DDL does not match strict structural template: {raw_ddl}")

        _, idx_schema, idx_name, tbl_schema, tbl_name, using_method, cols_clause = match.groups()

        if idx_schema and idx_schema.lower() != expected_schema.lower():
            raise ValueError(f"Index schema '{idx_schema}' does not match expected '{expected_schema}'")
        if idx_name.lower() != expected_index.lower():
            raise ValueError(f"Index name '{idx_name}' does not match expected '{expected_index}'")
        if tbl_schema and tbl_schema.lower() != expected_schema.lower():
            raise ValueError(f"Table schema '{tbl_schema}' does not match expected '{expected_schema}'")
        if tbl_name.lower() != expected_table.lower():
            raise ValueError(f"Table name '{tbl_name}' does not match expected '{expected_table}'")
        if using_method and using_method.lower() not in ("btree",):
            raise ValueError(f"Unexpected index access method '{using_method}'")

        # Parse and validate column names
        parsed_cols = [c.strip().strip('"').strip("'") for c in cols_clause.split(",")]
        if parsed_cols != expected_columns:
            raise ValueError(f"Indexed columns {parsed_cols} do not match expected {expected_columns}")

        return raw_ddl
    else:
        # Structured validation for SQLite or when raw DDL was not recorded
        cols = orig_def.get("columns")
        if cols != expected_columns:
            raise ValueError(f"Structured columns {cols} do not match expected {expected_columns}")
        cols_str = ", ".join(f'"{c}"' for c in expected_columns)
        return f'CREATE INDEX {expected_index} ON {expected_table} ({cols_str})'


def _reserve_nonce_atomic(
    conn,
    nonce: str,
    current_txid: int,
    cluster_id: str,
    target_revision: str,
    authorized_objects: List[str],
    signature_hex: str,
) -> Tuple[bool, str]:
    """Atomically reserves a single-use nonce in _alembic_consumed_tokens surviving rollback.

    Failure modes & transaction architecture (Phase 2.3D Tasks 2 & 5):
    1. Independent Connection: Connects via conn.engine to commit the nonce reservation
       independently of the outer migration transaction.
    2. Rollback Survival: If the migration transaction rolls back, this reservation row remains committed,
       permanently burning the token and preventing replay.
    3. Concurrency Protection: Uses `INSERT ... ON CONFLICT (nonce) DO NOTHING RETURNING nonce;`.
       PostgreSQL's primary key constraint guarantees exactly one concurrent session succeeds.
    4. Replay Detection: If ON CONFLICT triggers, we check if transaction_id == current_txid.
       If identical, multiple objects are permitted within the same transaction.
       If different, the token was consumed in an earlier transaction or another session -> REJECTED.
    5. Process Interruption / Crash Recovery: If a process crashes after reservation, the nonce remains
       committed with the dead transaction_id. Any retry will start a new transaction_id and be rejected.
       The operator must obtain a fresh authorization token.
    6. Connection Failure: If the reservation connection cannot be established or query fails,
       we fail closed immediately and never authorize destruction.
    """
    use_independent_conn = (
        hasattr(conn, "engine")
        and conn.engine is not None
        and not (conn.dialect.name == "sqlite" and ":memory:" in str(getattr(conn.engine, "url", "")))
    )

    try:
        if use_independent_conn:
            with conn.engine.connect() as res_conn:
                with res_conn.begin():
                    if "postgres" in conn.dialect.name.lower():
                        res_conn.execute(text("SET LOCAL statement_timeout = '5000ms';"))
                    res = res_conn.execute(
                        text("""
                            INSERT INTO _alembic_consumed_tokens (
                                nonce, transaction_id, cluster_id, target_revision, authorized_objects, signature, status
                            ) VALUES (
                                :nonce, :txid, :cluster, :rev, :objs, :sig, 'CONSUMED'
                            )
                            ON CONFLICT (nonce) DO NOTHING
                            RETURNING nonce;
                        """),
                        {
                            "nonce": nonce,
                            "txid": current_txid,
                            "cluster": cluster_id,
                            "rev": target_revision,
                            "objs": json.dumps(authorized_objects),
                            "sig": signature_hex,
                        },
                    )
                    ret = res.fetchone()
                    if ret and ret[0] == nonce:
                        return True, "RESERVED"

                    # Conflict: inspect existing reservation
                    check_row = res_conn.execute(
                        text("SELECT transaction_id FROM _alembic_consumed_tokens WHERE nonce = :nonce;"),
                        {"nonce": nonce},
                    ).fetchone()
                    if check_row and check_row[0] == current_txid:
                        return True, "SAME_TRANSACTION"
                    return False, f"REPLAY_REJECTED (consumed in txid {check_row[0] if check_row else 'unknown'})"
        else:
            # Fallback for SQLite in-memory connections where separate connection accesses distinct DB
            res = conn.execute(
                text("""
                    INSERT INTO _alembic_consumed_tokens (
                        nonce, transaction_id, cluster_id, target_revision, authorized_objects, signature, status
                    ) VALUES (
                        :nonce, :txid, :cluster, :rev, :objs, :sig, 'CONSUMED'
                    )
                    ON CONFLICT (nonce) DO NOTHING
                    RETURNING nonce;
                """),
                {
                    "nonce": nonce,
                    "txid": current_txid,
                    "cluster": cluster_id,
                    "rev": target_revision,
                    "objs": json.dumps(authorized_objects),
                    "sig": signature_hex,
                },
            )
            ret = res.fetchone()
            if ret and ret[0] == nonce:
                return True, "RESERVED"
            check_row = conn.execute(
                text("SELECT transaction_id FROM _alembic_consumed_tokens WHERE nonce = :nonce;"),
                {"nonce": nonce},
            ).fetchone()
            if check_row and check_row[0] == current_txid:
                return True, "SAME_TRANSACTION"
            return False, f"REPLAY_REJECTED (consumed in txid {check_row[0] if check_row else 'unknown'})"
    except Exception as exc:
        logger.error("[AUTH_RESERVATION_FAILED] Failed to reserve single-use nonce %s: %s", nonce, exc)
        return False, f"RESERVATION_ERROR: {exc}"


def verify_destruction_authorization(
    conn,
    target_revision: str,
    object_identity: str,
) -> bool:
    """Verifies authenticated out-of-band authorization for dropping a schema object.

    Security controls (Phase 2.3D):
    1. Cryptographic HMAC-SHA256 signature verification with validated >= 32 byte key material.
    2. Multi-key verification keyring support with explicit key ID (kid) and revocation registry.
    3. Missing, malformed, or undersized signing keys fail closed immediately. Never logs keys.
    4. Token binds exact cluster system identifier, target revision, authorized objects list,
       operation ('DOWNGRADE_DROP'), expiration timestamp, and unique nonce.
    5. Rejects wildcards in revision ('*') and authorized objects ('*').
    6. Atomic single-use nonce consumption via _alembic_consumed_tokens surviving rollback.
    """
    raw_token = os.getenv("EUREKA_DOWNGRADE_AUTH_TOKEN")
    if not raw_token or not raw_token.strip():
        return False

    try:
        parts = raw_token.strip().split(".")
        if len(parts) != 3:
            logger.warning("[AUTH_FORMAT_INVALID] Authorization token format invalid (expected header.<payload>.<sig>).")
            return False

        header_part, payload_b64, signature_hex = parts

        # 1. Decode JSON payload
        rem = len(payload_b64) % 4
        padded_b64 = payload_b64 + ("=" * (4 - rem) if rem else "")
        payload_bytes = base64.urlsafe_b64decode(padded_b64)
        payload = json.loads(payload_bytes.decode("utf-8"))

        # 2. Key Resolution & Cryptographic Verification
        trusted_keys, revoked_kids, active_kid = get_trusted_verification_keys()

        kid = None
        if header_part.startswith("v1:"):
            kid = header_part.split(":", 1)[1]
        elif header_part == "v1":
            kid = payload.get("kid", active_kid)
        else:
            logger.warning("[AUTH_HEADER_UNSUPPORTED] Unsupported token header: %s", header_part)
            return False

        if kid in revoked_kids:
            logger.warning("[AUTH_KEY_REVOKED] Token signed with revoked key ID '%s'. Authorization denied.", kid)
            return False

        if kid not in trusted_keys:
            logger.warning("[AUTH_KEY_UNKNOWN] Key ID '%s' not found in trusted verification keyring.", kid)
            return False

        key_bytes = trusted_keys[kid]

        expected_sig = hmac.new(key_bytes, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature_hex, expected_sig):
            logger.warning("[AUTH_SIGNATURE_MISMATCH] Cryptographic HMAC-SHA256 signature verification failed.")
            return False

        # 3. Validate required fields
        required_keys = {"cluster_id", "target_revision", "operation", "authorized_objects", "expires_at", "nonce"}
        if not required_keys.issubset(payload.keys()):
            logger.warning("[AUTH_PAYLOAD_INCOMPLETE] Payload missing required fields: %s", required_keys - set(payload.keys()))
            return False

        # 4. Check expiration
        now_epoch = time.time()
        if now_epoch > float(payload["expires_at"]):
            logger.warning("[AUTH_EXPIRED] Destruction authorization token has expired.")
            return False

        # 5. Check cluster binding (NO BYPASS!)
        cluster_id = get_cluster_system_identifier(conn)
        if str(payload["cluster_id"]) != cluster_id:
            logger.warning("[AUTH_CLUSTER_MISMATCH] Token cluster %s != DB cluster %s", payload["cluster_id"], cluster_id)
            return False

        # 6. Check target revision (NO WILDCARD!)
        if str(payload["target_revision"]) != target_revision or str(payload["target_revision"]) == "*":
            logger.warning("[AUTH_REV_MISMATCH] Token rev %s != target rev %s", payload["target_revision"], target_revision)
            return False

        # 7. Check operation
        if payload.get("operation") != "DOWNGRADE_DROP":
            logger.warning("[AUTH_OP_MISMATCH] Invalid operation %s (expected DOWNGRADE_DROP)", payload.get("operation"))
            return False

        # 8. Check exact object identity in authorized list (NO WILDCARD!)
        authorized_objects = payload.get("authorized_objects")
        if not isinstance(authorized_objects, list):
            return False
        if "*" in authorized_objects or object_identity == "*":
            logger.warning("[AUTH_WILDCARD_REJECTED] Wildcard authorization '*' is strictly prohibited.")
            return False
        if object_identity not in authorized_objects:
            logger.warning("[AUTH_OBJ_MISMATCH] Object %s not in authorized list %s", object_identity, authorized_objects)
            return False

        # 9. Atomic single-use nonce consumption surviving rollback (Tasks 2 & 5)
        # Note: ensure_ledger_tables is intentionally NOT called here on conn to prevent
        # acquiring catalog/table locks on conn within the active Alembic transaction.
        nonce = str(payload["nonce"])

        is_postgres = "postgres" in conn.dialect.name.lower()
        if is_postgres:
            current_txid = conn.execute(text("SELECT txid_current();")).scalar()
        else:
            current_txid = 1

        reserved, reason = _reserve_nonce_atomic(
            conn=conn,
            nonce=nonce,
            current_txid=current_txid,
            cluster_id=cluster_id,
            target_revision=target_revision,
            authorized_objects=authorized_objects,
            signature_hex=signature_hex,
        )
        if not reserved:
            logger.warning("[AUTH_REPLAY_REJECTED] Nonce reservation rejected: %s", reason)
            return False

        return True
    except Exception as exc:
        logger.warning("Error verifying authorization token: %s", exc)
        return False


def reconcile_post_crash_state(conn, telemetry_log_path: Optional[str] = None) -> Dict[str, Any]:
    """Reconciles migration state after an abnormal process termination or crash.
    
    Inspects telemetry records and verifies against current active alembic_version.
    """
    log_path = Path(telemetry_log_path) if telemetry_log_path else TELEMETRY_LOG_PATH
    if not log_path.exists():
        return {"reconciled": True, "details": "No telemetry log found"}

    events = []
    with open(log_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except Exception:
                    pass

    # Check active alembic_version
    current_alembic_rev = None
    try:
        current_alembic_rev = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1;")).scalar()
    except Exception:
        pass

    # Check for incomplete migration runs
    last_event = events[-1] if events else None
    divergence = False
    if last_event and "STARTED" in str(last_event.get("status", "")):
        divergence = True
        log_migration_telemetry(
            "POST_CRASH_RECONCILIATION",
            revision=last_event.get("revision", "unknown"),
            status="RECONCILED_DIVERGENCE",
            details={
                "last_event": last_event,
                "current_alembic_rev": current_alembic_rev,
            },
        )

    return {
        "reconciled": True,
        "divergence_detected": divergence,
        "last_attempted_revision": last_event.get("revision") if last_event else None,
        "current_alembic_revision": current_alembic_rev,
    }
