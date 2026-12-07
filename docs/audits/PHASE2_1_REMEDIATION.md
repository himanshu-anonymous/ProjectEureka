# PROJECT EUREKA — PHASE 2.1: CRITICAL MIGRATION SAFETY REMEDIATION REPORT

**Document ID:** `EUREKA-REM-2026-001`  
**Execution Date:** 2026-11-02  
**Working Branch:** `chore/database-migration-preparation`  
**Baseline Git Commit:** `49b60934991dac47bdf132b9d3244fe9720fdac9` (`main`)  
**Target RDBMS:** PostgreSQL 16 (Authoritative Database: `eureka_master`)  
**Authoritative Migration Head:** `005_harmonize_domain_schema`  
**Classification:** Critical Migration Remediation & Verification Evidence  

---

## 1. Executive Summary

Following the independent verification audit (`EUREKA-GATE-2026-002`) which returned **CONDITIONAL PASS**, Phase 2.1 was executed to resolve all identified migration safety hazards:

1. **Repaired Revision 004 Downgrade (Task 1):** Removed `op.drop_table('media_events')` from [`backend/alembic/versions/004_text_search_and_extraction.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/versions/004_text_search_and_extraction.py). Downgrading 004 now drops only the GIN indexes owned by revision 004 (`ix_media_events_fts`, `ix_media_events_trgm`), permanently eliminating the risk of data destruction for pre-existing records.
2. **Eliminated Initialization Bypass & Hardened Credential Passing (Task 2):** In [`backend/scripts/init_databases.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/scripts/init_databases.py) and [`backend/alembic/env.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/env.py), refactored Alembic execution to pass the live SQLAlchemy `Connection` object via `alembic_cfg.attributes['connection'] = conn`. Removed the silent `except Exception` fallback to `metadata.create_all()`. Any database or migration error now immediately halts execution, guaranteeing that unmanaged schemas are never produced.
3. **Implemented Duplicate Preflight Diagnostic in Migration 005 (Task 3):** Added duplicate key detection in [`backend/alembic/versions/005_harmonize_domain_schema.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/versions/005_harmonize_domain_schema.py). If conflicting `(source_id, payload_hash)` rows exist, the migration aborts with a `RuntimeError` displaying the exact conflicting keys and manual resolution instructions without altering or deleting any rows.
4. **Exhaustive Schema Drift Classification (Task 4):** Completed [`docs/audits/PHASE2_SCHEMA_DIFF_CLASSIFICATION.md`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/docs/audits/PHASE2_SCHEMA_DIFF_CLASSIFICATION.md), categorizing and explaining all 85 reported diff items.
5. **Preserved Legacy SAVI Persistence (Task 5):** Confirmed `intelligence_master` and `mv_top_impact_intelligence` are isolated to the legacy SAVI subsystem and documented the architecture decision.
6. **Empirical PostgreSQL 16 Verification (Task 6):** 10 automated Alembic integration tests and 19 regression tests passed with 100% pass rate.

---

## 2. Remediated Files & Technical Implementations

### 2.1 Task 1: Non-Destructive Downgrade in Revision 004
- **File:** [`backend/alembic/versions/004_text_search_and_extraction.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/versions/004_text_search_and_extraction.py)
- **Change:**
  ```python
  # In downgrade():
  op.drop_table('extraction_checkpoints')
  op.drop_table('extracted_relations')
  op.drop_table('entity_mentions')
  op.drop_table('extracted_entities')

  # Note on media_events:
  # media_events may have pre-existed revision 004 or may have been created during upgrade.
  # To avoid destructive data loss of pre-existing records during rollback, downgrade
  # drops only the GIN indexes owned by revision 004 (ix_media_events_fts, ix_media_events_trgm)
  # and intentionally preserves the media_events table and its data.
  ```
- **Validation:** Tested with pre-existing data: all records survived downgrade to 003 without table removal.

---

### 2.2 Task 2: Credential Passing via Connection Attribute & Removal of Fallback
- **File 1:** [`backend/alembic/env.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/env.py)
  ```python
  def run_migrations_online() -> None:
      """Run migrations in 'online' mode."""
      # Check if a pre-existing connection was passed via config.attributes
      connection = config.attributes.get("connection", None)
      if connection is not None:
          context.configure(
              connection=connection, target_metadata=target_metadata
          )
          with context.begin_transaction():
              context.run_migrations()
          return
      ...
  ```
- **File 2:** [`backend/scripts/init_databases.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/scripts/init_databases.py)
  ```python
  # 1. Apply authoritative Alembic migrations up to head via active connection
  from pathlib import Path
  from alembic.config import Config
  from alembic import command

  backend_dir = Path(__file__).resolve().parent.parent
  alembic_ini_path = backend_dir / "alembic.ini"
  alembic_dir_path = backend_dir / "alembic"

  alembic_cfg = Config(str(alembic_ini_path))
  alembic_cfg.set_main_option("script_location", str(alembic_dir_path))

  logger.info("Applying Alembic migrations up to head via active connection...")
  with engine.connect() as conn:
      alembic_cfg.attributes["connection"] = conn
      command.upgrade(alembic_cfg, "head")
      conn.commit()
  logger.info("  [OK] Authoritative Alembic schema applied to head.")
  ```
- **Validation:** Zero password strings or masks rendered; failed migrations propagate immediately; no unmanaged schema generated.

---

### 2.3 Task 3: Duplicate Key Preflight in Migration 005
- **File:** [`backend/alembic/versions/005_harmonize_domain_schema.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/versions/005_harmonize_domain_schema.py)
- **Change:**
  ```python
  # 15. Repair raw_events source_hash index uniqueness with duplicate preflight check
  if inspector.has_table('raw_events'):
      dup_query = sa.text("""
          SELECT source_id, payload_hash, count(*) AS dup_count
          FROM raw_events
          GROUP BY source_id, payload_hash
          HAVING count(*) > 1
      """)
      duplicates = bind.execute(dup_query).fetchall()
      if duplicates:
          sample_details = [
              f"source_id={r[0]}, payload_hash={r[1]} (count={r[2]})"
              for r in duplicates[:10]
          ]
          sample_str = "; ".join(sample_details)
          err_msg = (
              f"Cannot create unique index 'ix_raw_events_source_hash' on raw_events: "
              f"found {len(duplicates)} duplicate (source_id, payload_hash) group(s). "
              f"Sample conflicting pairs: [{sample_str}]. "
              "Manual resolution required before running migration 005. "
              "Resolution procedure: Inspect conflicting rows in raw_events, identify canonical records, "
              "repoint any dependent normalized_records foreign keys, and safely remove redundant duplicate records."
          )
          raise RuntimeError(err_msg)
  ```
- **Validation:** When duplicate records exist, migration halts with actionable diagnostics; PostgreSQL rolls back the transaction cleanly; all rows are preserved.
- **IMPORTANT ARCHITECTURAL DIRECTIVE ON DUPLICATE CLEANUP:**
  Automatic `DELETE ... WHERE id NOT IN (SELECT MIN(id)...)` queries are **strictly prohibited**. Because `normalized_records.raw_event_id` has an `ondelete="CASCADE"` foreign key, deleting an arbitrary duplicate `raw_event` cascades to delete downstream `normalized_records`, `event_source_links`, and `binding_decisions`. Furthermore, UUIDv4 identifiers are pseudo-random; `MIN(uuid)` does not select the oldest or canonical record. Any duplicate cleanup must occur through a separate, reviewed procedure that inspects dependent foreign keys and archives duplicates before removal.

---

## 3. Architecture Decision on `intelligence_master` (Task 5)

### Investigation Findings
- `intelligence_master` and `mv_top_impact_intelligence` are used exclusively by the legacy SAVI subsystem ([`src/savi/persistence/postgres_store.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/src/savi/persistence/postgres_store.py), [`src/savi/api/main.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/src/savi/api/main.py)).
- Project EUREKA core services (`eureka.services.*`, `eureka.api.*`) query authoritative tables (`canonical_events`, `normalized_records`, `media_events`, `pillar_score_snapshots`).
- `intelligence_master` is **not** declared in `eureka.models.orm` or `eureka.db.models`.

### Decision
**DECISION UNRESOLVED (Preserved in place):**
- In accordance with Task 5, neither `intelligence_master` nor `mv_top_impact_intelligence` was deleted, migrated, or retired.
- `init_databases.py` retains the custom creation block for PostgreSQL environments.
- Migration 006 is deliberately not introduced until product management formally determines whether to fold SAVI legacy tables into Alembic or decommission SAVI persistence.

---

## 4. Verification Evidence & Test Execution Results (Task 6)

### 4.1 Automated Alembic Migration Tests (PostgreSQL 16)
Command: `uv run pytest backend/tests/test_alembic_migrations.py -v`

```
backend\tests\test_alembic_migrations.py::test_01_clean_upgrade_to_head PASSED          [ 10%]
backend\tests\test_alembic_migrations.py::test_02_all_40_orm_tables_exist PASSED         [ 20%]
backend\tests\test_alembic_migrations.py::test_03_pillar_score_snapshots_repaired PASSED  [ 30%]
backend\tests\test_alembic_migrations.py::test_04_raw_events_unique_constraint PASSED    [ 40%]
backend\tests\test_alembic_migrations.py::test_05_media_events_structure_and_indexes PASSED [ 50%]
backend\tests\test_alembic_migrations.py::test_06_autogenerate_produces_zero_missing_tables PASSED [ 60%]
backend\tests\test_alembic_migrations.py::test_07_downgrade_and_reupgrade_cycle PASSED   [ 70%]
backend\tests\test_alembic_migrations.py::test_08_media_events_pre_existing_data_survives_downgrade PASSED [ 80%]
backend\tests\test_alembic_migrations.py::test_09_raw_events_duplicate_preflight_abort PASSED [ 90%]
backend\tests\test_alembic_migrations.py::test_10_init_databases_connection_attribute_no_fallback PASSED [100%]

====================== 10 passed, 12 warnings in 12.31s =======================
```

### 4.2 Database Safety & Scoring Regression Tests
Command: `uv run pytest backend/tests/test_database_safety.py backend/tests/test_scoring_engine.py -v`

```
backend\tests\test_database_safety.py::test_development_fallback_disabled PASSED         [  5%]
backend\tests\test_database_safety.py::test_development_fallback_explicitly_enabled PASSED [ 10%]
backend\tests\test_database_safety.py::test_production_fallback_disabled PASSED          [ 15%]
backend\tests\test_database_safety.py::test_production_fallback_requested_and_rejected PASSED [ 21%]
backend\tests\test_database_safety.py::test_staging_fallback_requested_and_rejected PASSED [ 26%]
backend\tests\test_database_safety.py::test_postgresql_outage_does_not_redirect_production_writes PASSED [ 31%]
backend\tests\test_database_safety.py::test_postgresql_recovery_does_not_expose_divergent_sqlite_data PASSED [ 36%]
backend\tests\test_database_safety.py::test_non_connection_errors_not_swallowed PASSED    [ 42%]
backend\tests\test_database_safety.py::test_production_rejects_sqlite_database_url PASSED [ 47%]
backend\tests\test_database_safety.py::test_unsupported_database_url_scheme_rejected PASSED [ 52%]
backend\tests\test_database_safety.py::test_sqlite_database_url_in_allowed_environments PASSED [ 57%]
backend\tests\test_database_safety.py::test_production_accepts_valid_postgresql_database_url PASSED [ 63%]
backend\tests\test_database_safety.py::test_database_url_driver_translation PASSED        [ 68%]
backend\tests\test_database_safety.py::test_check_sync_db_health_fails_during_postgres_outage_despite_dev_fallback PASSED [ 73%]
backend\tests\test_database_safety.py::test_check_sync_db_health_success_when_postgres_healthy PASSED [ 78%]
backend\tests\test_scoring_engine.py::test_scoring_weights_sum_to_100_no_tat PASSED       [ 84%]
backend\tests\test_scoring_engine.py::test_volume_pillar_saturation PASSED               [ 89%]
backend\tests\test_scoring_engine.py::test_sentiment_pillar_nsi_mapping PASSED           [ 94%]
backend\tests\test_scoring_engine.py::test_crisis_sla_zero_rumors_critical_rule PASSED   [100%]

============================= 19 passed in 4.99s ==============================
```

**Total Verified Tests:** 29 passed, 0 failed.

---

## 5. Git Status and Diff Summary

### 5.1 Git Working Tree
```
On branch chore/database-migration-preparation
Changes not staged for commit:
  modified:   backend/alembic/env.py
  modified:   backend/alembic/versions/004_text_search_and_extraction.py
  modified:   backend/scripts/init_databases.py
  modified:   backend/scripts/multiply_database.py

Untracked files:
  backend/alembic/versions/005_harmonize_domain_schema.py
  backend/tests/test_alembic_migrations.py
  docs/audits/
```

### 5.2 Scripts Hardening (`init_databases.py` & `multiply_database.py`)
Both database runner scripts (`backend/scripts/init_databases.py` and `backend/scripts/multiply_database.py`) have been updated to execute authoritative Alembic migrations (`command.upgrade(alembic_cfg, "head")`) via active database connection rather than calling `metadata.create_all()`. Raw `create_all()` is retained exclusively as a fallback for local SQLite file stores.

---

## 6. Blockers & Pre-Migration Checklist for Linux Mint Server

All P0/P1 migration safety issues are now fully resolved. The mandatory operational prerequisites for server migration are:

1. **PostgreSQL Extensions (MANDATORY):**
   - **`pgvector` (CRITICAL):** Migration 002 executes `CREATE EXTENSION IF NOT EXISTS vector;`. `pgvector` is **NOT** included in `postgresql-contrib`. It MUST be installed via `postgresql-16-pgvector` (available from the official PostgreSQL PGDG apt repository) or built from source.
   - **`pg_trgm`:** Migration 004 executes `CREATE EXTENSION IF NOT EXISTS pg_trgm;`, provided by `postgresql-contrib-16`.
   - **Extension Privileges:** The database connection user must have superuser (`postgres`) or database owner privileges with trusted extension permissions.
2. **PostgreSQL Encoding & Locale:** Ensure the cluster database `eureka_master` is created with `ENCODING = 'UTF8'` and `LC_COLLATE = 'en_US.UTF-8'` (requires `sudo locale-gen en_US.UTF-8`) or `C.UTF-8`.
3. **Fail-Closed Configuration:** Server environments must provide a valid `DATABASE_URL` pointing to PostgreSQL. The fail-closed database resolver (`eureka.core.db_resolution`) strictly terminates execution if PostgreSQL is unreachable, blocking any unintended fallback to SQLite.
4. **Data Deduplication Preflight:** If importing legacy `raw_events` data prior to running 005, verify zero duplicate `(source_id, payload_hash)` rows exist.
5. **Cloudflare Tunnel SSH Access:** Verify developer workstation can reach PostgreSQL on the Linux Mint server via local SSH port-forwarding (`ssh -L 5432:127.0.0.1:5432 ...`). PostgreSQL `listen_addresses` must remain bound strictly to `127.0.0.1`. Never expose port 5432 to the public internet.

**Phase 2.1 is complete and ready for human review and approval.**
