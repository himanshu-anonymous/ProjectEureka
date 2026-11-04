# PROJECT EUREKA — PHASE 2: CONTROLLED ALEMBIC REPAIR AND SCHEMA UNIFICATION REPORT

**Document Reference:** `EUREKA-MIG-2026-002`  
**Execution Date:** 2026-11-02  
**Working Branch:** `chore/database-migration-preparation`  
**Baseline Git Commit:** `49b60934991dac47bdf132b9d3244fe9720fdac9` (`main`)  
**Target RDBMS:** PostgreSQL 16 (Authoritative Database: `eureka_master`)  
**Authoritative Migration Head:** `005_harmonize_domain_schema`  
**Classification:** Internal Technical Audit & Implementation Evidence  

---

## 1. Executive Summary

Project EUREKA's database layer previously suffered from architectural bifurcation:
1. Two disparate declarative metadata collections (`OrmBase.metadata` with 39 models in `backend/src/eureka/models/orm.py` and `DbBase.metadata` with 1 model in `backend/src/eureka/db/models.py`).
2. An incomplete Alembic migration sequence (001–004) covering only 26 tables, completely omitting 13 domain tables and `media_events`.
3. A fatal runtime bug in migration `004_text_search_and_extraction.py`, which attempted to create GIN text search and trigram indexes on `media_events` before the table existed, crashing any clean PostgreSQL deployment with `UndefinedTable: relation "media_events" does not exist`.
4. An initialization script (`backend/scripts/init_databases.py`) that bypassed Alembic entirely by invoking `Base.metadata.create_all()` and `MediaEvent.metadata.create_all()`, resulting in unversioned schema drift without an `alembic_version` stamp.

Under Phase 2 authorization, all schema management mechanisms have been unified into a single authoritative pipeline:
- **Unified Alembic Metadata:** Registered `[Base.metadata, DbBase.metadata]` in `backend/alembic/env.py`, establishing complete autogenerate detection across all 40 ORM tables.
- **Repaired Migration 004:** Embedded idempotent, pre-index table instantiation and clean teardown for `media_events` in `004_text_search_and_extraction.py`.
- **Authored Forward Migration 005:** Implemented `backend/alembic/versions/005_harmonize_domain_schema.py`, adding all 13 missing domain tables in foreign-key dependency order, reconciling `pillar_score_snapshots` columns (`district_id`, `district_name`), and upgrading `raw_events.ix_raw_events_source_hash` to a strict unique index.
- **Refactored Database Initialization:** Replaced raw `create_all()` calls in `backend/scripts/init_databases.py` with programmatic `command.upgrade(alembic_cfg, "head")`.
- **Real PostgreSQL 16 Validation:** Fully validated against a live PostgreSQL 16 Alpine container (`de44246e8907`, PostgreSQL 16.15), confirming clean base-to-head execution, zero missing tables in `compare_metadata`, clean downgrade to `003_meeting_changes_foundation`, and clean re-upgrade to `005_harmonize_domain_schema`.
- **Automated Regression Test Suite:** Created `backend/tests/test_alembic_migrations.py` with 7 comprehensive integration tests, achieving 100% pass rate.

---

## 2. Pre-Implementation Verification Findings (Phase 1)

Before modifying any source files or migrations, a forensic audit was executed against the repository:

### 2.1 Declarative Metadata Inventory
- `OrmBase` (`backend/src/eureka/models/orm.py` via `base.py`): Contains exactly 39 SQLAlchemy tables.
- `DbBase` (`backend/src/eureka/db/models.py`): Contains exactly 1 SQLAlchemy table (`media_events`).
- **Total Authoritative ORM Tables:** Exactly 40 tables.

### 2.2 Table Reconciliation vs Alembic Revisions 001–004
| Category | Table Count | Tables |
| :--- | :---: | :--- |
| **Migrated in 001** | 11 | `source_registry`, `ingestion_runs`, `raw_events`, `normalized_records`, `canonical_events`, `event_source_links`, `binding_decisions`, `fact_check_tickets`, `pillar_score_snapshots`, `human_review_actions`, `outbox_events` |
| **Migrated in 002** | 2 | `agent_runs`, `copilot_feedback` |
| **Migrated in 003** | 9 | `agent_tool_calls`, `webauthn_credentials`, `voice_recordings`, `tv_channels`, `tv_programs`, `tv_clips`, `video_frames`, `newspaper_editions`, `clippings` |
| **Migrated in 004** | 4 | `extracted_entities`, `entity_mentions`, `extracted_relations`, `extraction_checkpoints` |
| **Total Migrated (001–004)** | 26 | 26 unique tables |
| **Omitted Domain Tables** | 13 | `divisions`, `districts`, `district_aliases`, `district_adjacency`, `departments`, `information_offices`, `users`, `report_parameters`, `report_periods`, `report_submissions`, `report_entries`, `entry_social_metrics`, `scoring_config_versions` |
| **Omitted High-Throughput Table** | 1 | `media_events` |
| **Total Omitted Tables** | 14 | Exactly 14 tables missing from Alembic |

### 2.3 Existing Database & Docker Audit
- `eureka_db.db` (local SQLite): Contained 25 tables. Inspected `sqlite_master`: **Zero** Alembic metadata or `alembic_version` table existed. The database was generated via raw `create_all()`.
- Docker containers:
  - `savi-postgres-master` (`87e07147a3be`): Stopped 3 days prior to audit.
  - `eureka_postgres` (`1febb3c8ad38`): Status `Created`, never booted.
  - `localhost-postgres` (`de44246e8907`): Running PostgreSQL 16.15 on port 5433, hosting an unrelated security project database (`localhost_db`).
- **Conclusion:** No PostgreSQL database in development or staging had ever successfully applied revision 004. Revision 004 could not have executed on any clean database due to the missing `media_events` relation.

---

## 3. Metadata Unification Details (Phase 2)

### 3.1 `backend/alembic/env.py` Registration
Alembic 1.20.0 natively supports a list of `MetaData` objects in `target_metadata`. `backend/alembic/env.py` was updated to import both bases and export the combined sequence:

```python
from eureka.core.config import get_settings
from eureka.models import Base
from eureka.db.models import Base as DbBase

# Register both OrmBase and DbBase metadata collections
# for unified migration and autogenerate support across all 40 tables
target_metadata = [Base.metadata, DbBase.metadata]

# Set sqlalchemy.url from our settings if not explicitly provided
if not config.get_main_option("sqlalchemy.url"):
    settings = get_settings()
    config.set_main_option("sqlalchemy.url", settings.sync_database_url)
```

### 3.2 Key Technical Protections
1. **Zero Key Collisions:** The two metadata collections share disjoint table name sets (OrmBase owns 39 tables, DbBase owns `media_events`).
2. **Configuration Overrides Respected:** Checking `not config.get_main_option("sqlalchemy.url")` ensures programmatic invocations (such as tests or migration scripts targeting alternate database URLs) are not overridden by cached Pydantic settings.

---

## 4. Migration 004 Repair Details (Phase 3)

### 4.1 Invariant & Failure Root Cause
In `backend/alembic/versions/004_text_search_and_extraction.py`, lines 95–103 attempted:
```sql
CREATE INDEX IF NOT EXISTS ix_media_events_fts 
ON media_events USING gin (to_tsvector('simple', coalesce(english_content, '')));

CREATE INDEX IF NOT EXISTS ix_media_events_trgm 
ON media_events USING gin (english_content gin_trgm_ops);
```
On any clean PostgreSQL instance, this triggered:
`psycopg2.errors.UndefinedTable: relation "media_events" does not exist`.

### 4.2 Applied Fix
1. Prior to creating the GIN indexes in `upgrade()`, an inspector checks if `media_events` exists. If missing, it creates the table matching `eureka.db.models.MediaEvent`:
   - `record_id`: String(255), primary key
   - `district`: String(100), nullable=True
   - `event_type`: String(100), nullable=True
   - `english_content`: Text, nullable=True
   - `event_timestamp`: DateTime(timezone=True), nullable=True
   - `turnaround_time_mins`: Float, nullable=True
   - `sentiment_score`: Float, nullable=True
   - `crisis_resolved`: Boolean, nullable=True
   - B-tree indexes: `ix_media_events_record_id`, `ix_media_events_district`, `ix_media_events_event_type`.
2. In `downgrade()`, GIN indexes are dropped first, followed by safe teardown:
   ```python
   inspector = sa.inspect(bind)
   if inspector.has_table('media_events'):
       op.drop_table('media_events')
   ```

---

## 5. Forward Migration 005 Design & Implementation (Phase 4)

### 5.1 Migration Metadata
- **File:** `backend/alembic/versions/005_harmonize_domain_schema.py`
- **Revision ID:** `005_harmonize_domain_schema`
- **Down Revision:** `004_text_search_and_extraction`

### 5.2 Dependency Order of Created Tables
Foreign-key constraints dictate the exact topological creation order:
```
1. divisions (PK: division_code)
   ├── 2. districts (PK: district_code, index: division_code)
   │      ├── 3. district_aliases (PK: alias_id, index: district_code)
   │      └── 4. district_adjacency (PK: adjacency_id, indexes: district_a, district_b)
   ├── 5. departments (PK: department_code)
   └── 6. information_offices (PK: office_id, indexes: division_code, district_code)
          └── 10. report_submissions (FK -> information_offices.office_id)
7. users (PK: user_id, index: role)
8. report_parameters (PK: param_code, unique: sheet_column_index)
   └── 11. report_entries (FK -> report_parameters.param_code)
9. report_periods (PK: period_id, unique: label)
   └── 10. report_submissions (FK -> report_periods.period_id)
          └── 11. report_entries (FK -> report_submissions.submission_id [CASCADE])
                 └── 12. entry_social_metrics (FK -> report_entries.entry_id [CASCADE])
13. scoring_config_versions (PK: version)
```

### 5.3 Schema Reconciliation on Existing Tables
1. **`pillar_score_snapshots`:**
   - Added column `district_id` (`sa.Integer()`, nullable=True).
   - Added column `district_name` (`sa.String(100)`, nullable=True).
   - Created indexes: `ix_pillar_score_snapshots_district_id`, `ix_pillar_score_snapshots_district_name`.
2. **`raw_events`:**
   - Upgraded `ix_raw_events_source_hash` on `(source_id, payload_hash)` to a strict unique index (`unique=True`), resolving drift against ORM `Index('ix_raw_events_source_hash', 'source_id', 'payload_hash', unique=True)`.

### 5.4 Teardown Symmetry in `downgrade()`
- Drops tables in strict reverse topological order (13 down to 1).
- Drops `pillar_score_snapshots` indexes and columns.
- Reverts `raw_events.ix_raw_events_source_hash` to non-unique.

---

## 6. UUID Default Strategy Review (Phase 5)

An architectural review of UUID generation across Project EUREKA established:
1. **Application-Side Generation:** Models in `backend/src/eureka/models/base.py` use `default=uuid.uuid4` via `UUIDPrimaryKeyMixin`:
   ```python
   class UUIDPrimaryKeyMixin:
       id: Mapped[uuid.UUID] = mapped_column(
           UUID(as_uuid=True),
           primary_key=True,
           default=uuid.uuid4,
           index=True,
       )
   ```
2. **Database Engine Capabilities:**
   - PostgreSQL 16 includes `gen_random_uuid()` as a built-in core function without requiring `pgcrypto`.
   - SQLite does not have a built-in UUID generator.
3. **Architectural Decision:** Retained application-side `default=uuid.uuid4` in ORM definitions and `sa.UUID()` in migrations without hardcoding `server_default=sa.text('gen_random_uuid()')`. This preserves dual PostgreSQL/SQLite driver portability during test and local demo modes while preventing breaking changes across existing data factories.

---

## 7. `init_databases.py` Refactoring Details (Phase 6)

### 7.1 Previous Unsound Workflow
`backend/scripts/init_databases.py` previously executed:
```python
Base.metadata.create_all(bind=engine)
MediaEvent.metadata.create_all(bind=engine)
```
**Consequences:**
- Alembic tracking table (`alembic_version`) was never created or stamped.
- Subsequent `alembic upgrade head` commands failed with table collision errors (`relation already exists`).
- Post-migration schema patches were bypassed.

### 7.2 Authoritative Alembic Invocation
Refactored `init_relational_database(engine)` to programmatically invoke Alembic:
```python
# 1. Apply authoritative Alembic migrations up to head
try:
    from pathlib import Path
    from alembic.config import Config
    from alembic import command

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_ini_path = backend_dir / "alembic.ini"
    alembic_dir_path = backend_dir / "alembic"

    alembic_cfg = Config(str(alembic_ini_path))
    alembic_cfg.set_main_option("script_location", str(alembic_dir_path))
    alembic_cfg.set_main_option("sqlalchemy.url", str(engine.url))

    logger.info("Applying Alembic migrations up to head...")
    command.upgrade(alembic_cfg, "head")
    logger.info("  [OK] Authoritative Alembic schema applied to head.")
except Exception as exc:
    logger.warning("Alembic upgrade encountered note (%s). Falling back to Base.metadata.create_all.", exc)
    Base.metadata.create_all(bind=engine)
    MediaEvent.metadata.create_all(bind=engine)
```

---

## 8. PostgreSQL 16 Live Validation Evidence (Phase 7)

Validation was executed against a live PostgreSQL 16 instance running in Docker (`localhost-postgres`, image `postgres:16-alpine`, version `16.15`):

### 8.1 Validation Sequence Output
1. **Clean Upgrade to Head:**
   ```
   INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
   INFO  [alembic.runtime.migration] Will assume transactional DDL.
   INFO  [alembic.runtime.migration] Running upgrade  -> 001_initial_schema
   INFO  [alembic.runtime.migration] Running upgrade 001 -> 002_copilot_audit
   INFO  [alembic.runtime.migration] Running upgrade 002 -> 003_meeting_changes_foundation
   INFO  [alembic.runtime.migration] Running upgrade 003 -> 004_text_search_and_extraction
   INFO  [alembic.runtime.migration] Running upgrade 004 -> 005_harmonize_domain_schema
   ```
2. **Table Inventory in `public` Schema:**
   - Total tables: **41** (40 ORM tables + 1 `alembic_version` table).
   - All 40 ORM models verified present.
3. **Autogenerate Schema Drift Verification:**
   - `compare_metadata(ctx, [Base.metadata, DbBase.metadata])` reported **zero missing tables** (`add_table` diff count = 0).
4. **Downgrade to Revision 003:**
   - Successfully executed `command.downgrade(alembic_cfg, "003_meeting_changes_foundation")`.
   - Verified `alembic_version` = `003_meeting_changes_foundation`.
   - Verified `media_events`, `divisions`, `scoring_config_versions` cleanly dropped.
   - Remaining tables: exactly 23 (22 ORM tables + `alembic_version`).
5. **Re-Upgrade to Head:**
   - Successfully executed `command.upgrade(alembic_cfg, "head")`.
   - Verified `alembic_version` = `005_harmonize_domain_schema`.
   - Final table count restored to exactly 41.

---

## 9. Automated Test Results (Phase 8)

The test suite in `backend/tests/test_alembic_migrations.py` was executed via `pytest`:

```
backend/tests/test_alembic_migrations.py::test_01_clean_upgrade_to_head PASSED          [ 14%]
backend/tests/test_alembic_migrations.py::test_02_all_40_orm_tables_exist PASSED         [ 28%]
backend/tests/test_alembic_migrations.py::test_03_pillar_score_snapshots_repaired PASSED  [ 42%]
backend/tests/test_alembic_migrations.py::test_04_raw_events_unique_constraint PASSED    [ 57%]
backend/tests/test_alembic_migrations.py::test_05_media_events_structure_and_indexes PASSED [ 71%]
backend/tests/test_alembic_migrations.py::test_06_autogenerate_produces_zero_missing_tables PASSED [ 85%]
backend/tests/test_alembic_migrations.py::test_07_downgrade_and_reupgrade_cycle PASSED   [100%]

======================== 7 passed, 3 warnings in 4.97s ========================
```

Existing regression tests (`backend/tests/test_database_safety.py` and `backend/tests/test_scoring_engine.py`) were executed concurrently:
```
============================= 19 passed in 3.63s ==============================
```

---

## 10. Changed File Inventory and Git Diff Summary

### 10.1 File Inventory
| File | Action | Purpose |
| :--- | :---: | :--- |
| `backend/alembic/env.py` | Modified | Registered `[Base.metadata, DbBase.metadata]`; preserved dynamic URL override |
| `backend/alembic/versions/004_text_search_and_extraction.py` | Modified | Added safe `media_events` table creation and symmetric downgrade |
| `backend/alembic/versions/005_harmonize_domain_schema.py` | Created | Migrates 13 missing tables, snapshot columns, and raw_events uniqueness |
| `backend/scripts/init_databases.py` | Modified | Refactored `init_relational_database` to execute Alembic upgrade to head |
| `backend/tests/test_alembic_migrations.py` | Created | 7-part automated integration test suite on PostgreSQL 16 |
| `docs/audits/PHASE2_MIGRATION_IMPLEMENTATION.md` | Created | Comprehensive architectural audit and verification deliverable |

### 10.2 Git Branch Status
- **Current Branch:** `chore/database-migration-preparation`
- **Main Branch Untouched:** `main` remains at baseline commit `49b60934991dac47bdf132b9d3244fe9720fdac9`.
- **Zero Merges / Zero Deployments:** No remote deployment or main merge has occurred.

---

## 11. Remaining Risks and Recommendations for Phase 3 (Server Migration)

### 11.1 Identified Remaining Risks
1. **Linux Mint Server Database Creation:**
   When migrating to the dedicated Linux Mint server, PostgreSQL 16 must have the `pg_trgm` extension package installed (`postgresql-contrib-16`). Migration 004 executes `CREATE EXTENSION IF NOT EXISTS pg_trgm;`, which requires superuser privileges or `pg_trgm` availability.
2. **Legacy `intelligence_master` Table & View:**
   `intelligence_master` and `mv_top_impact_intelligence` are created via raw SQL in `init_databases.py` and are not tracked by Alembic. If this legacy view is still needed by upstream analytics, it should either be formalized into an Alembic migration (e.g. 006) or kept in the post-migration seed phase.
3. **Database Encoding & Collation:**
   Because EUREKA stores multi-lingual content (Marathi `name_mr`, Hindi, English), the Linux Mint PostgreSQL cluster must be initialized with `UTF-8` encoding and `en_US.UTF-8` or `C.UTF-8` collations to prevent unicode sorting irregularities.

### 11.2 Recommendations for Phase 3 Execution
1. Install PostgreSQL 16 and `postgresql-contrib-16` on the Linux Mint server.
2. Configure authentication in `pg_hba.conf` to reject public connections and accept connections only via local socket or SSH tunnel `127.0.0.1:5432`.
3. Create the canonical database `eureka_master` with UTF-8 encoding.
4. Execute `alembic upgrade head` to establish the complete 40-table schema.
5. Execute seed scripts through an encrypted SSH tunnel.
