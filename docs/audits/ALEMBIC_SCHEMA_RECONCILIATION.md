# PROJECT EUREKA: FORENSIC ALEMBIC SCHEMA RECONCILIATION REPORT

**Document Reference:** `EUREKA-RECON-2026-001`  
**Classification:** Enterprise Engineering / Restricted Internal  
**Author:** Principal PostgreSQL Architect & Database Migration Engineer  
**Audit Reference:** `EUREKA-AUDIT-2026-001`  
**Repository Baseline:** `main` at `49b60934991dac47bdf132b9d3244fe9720fdac9`  
**Target RDBMS:** PostgreSQL 16 (Target Canonical Database: `eureka_master`)  
**Status:** Forensic Analysis Complete — Pre-Implementation Phase (No modifications applied)  

---

## 1. Executive Summary

This investigation delivers a complete forensic reconciliation of all SQLAlchemy ORM models, declarative Base metadata, existing Alembic migration revisions (`001` through `004`), and database initialization routines in Project EUREKA.

### Authoritative Schema Metrics
- **Total Declarative Bases in Codebase:** **2** (`eureka.models.base.Base` and `eureka.db.models.Base`).
- **Total Defined SQLAlchemy Tables in Repository:** **40 tables** (39 in `OrmBase` + 1 in `DbBase`).
- **Total Tables Created by Existing Alembic Migrations (`001`–`004`):** **26 tables**.
- **Total Missing Tables from Alembic:** **14 tables** (13 core domain tables in `OrmBase` + 1 high-throughput table `media_events` in `DbBase`).
- **Schema Drift within Migrated Tables:** 1 critical column drift detected in `pillar_score_snapshots` (`district_id` and `district_name` exist in ORM but are omitted from Alembic), and 1 index constraint drift detected in `raw_events` (`ix_raw_events_source_hash` is unique in ORM but non-unique in Alembic).
- **Migration 004 Crash Invariant:** Migration `004_text_search_and_extraction.py` executes raw SQL creating GIN full-text search and trigram indexes on `media_events`. On any fresh PostgreSQL database running `alembic upgrade head`, migration `004` aborts with `relation "media_events" does not exist` because `media_events` was never created in revisions `001`, `002`, or `003`.
- **Database Initialization Divergence:** `backend/scripts/init_databases.py` creates 25 tables via `Base.metadata.create_all()` and `MediaEvent.metadata.create_all()`, bypassing Alembic entirely and leaving `alembic_version` uninitialized.

---

## 2. Declarative Base Inventory

The EUREKA repository defines two separate, decoupled SQLAlchemy declarative metadata bases:

```
+----------------------------------------------------------------------------------------------------+
|                                    DECLARATIVE BASE REGISTRATION                                   |
+----------------------+------------------------------------+----------------+-----------------------+
| Base Identifier      | Defining Python Module             | Class Name     | Registered Tables     |
+----------------------+------------------------------------+----------------+-----------------------+
| **OrmBase**          | backend/src/eureka/models/base.py  | class Base(Dec | 39 Tables             |
|                      | (models declared in orm.py)        | larativeBase)  | (All primary entities)|
+----------------------+------------------------------------+----------------+-----------------------+
| **DbBase**           | backend/src/eureka/db/models.py    | Base = declara | 1 Table               |
|                      |                                    | tive_base()    | (media_events)        |
+----------------------+------------------------------------+----------------+-----------------------+
```

### Critical Base Decoupling Impact
In `backend/alembic/env.py`:
- Line 14: `from eureka.models import Base`
- Line 27: `target_metadata = Base.metadata`
Alembic's autogenerate and metadata inspection **only binds to `OrmBase`**. `DbBase` (which defines `media_events`) is never imported or bound in `alembic/env.py`. As a direct consequence, Alembic is completely blind to `media_events`.

---

## 3. Verified Authoritative Table Inventory (All 40 Tables)

Forensically extracted from runtime SQLAlchemy metadata inspection:

| # | Table Name | Defining File | Declarative Base | Primary Key | Total Cols | Physical Foreign Keys | Unique Constraints | Indexes Defined |
| :- | :--- | :--- | :--- | :--- | :-: | :--- | :--- | :--- |
| 1 | `source_registry` | `models/orm.py:37` | `OrmBase` | `id` (UUID) | 10 | None | `name` | `id`, `lane`, `is_active` |
| 2 | `ingestion_runs` | `models/orm.py:55` | `OrmBase` | `id` (UUID) | 8 | `source_id -> source_registry.id` | None | `id`, `source_id`, `status` |
| 3 | `raw_events` | `models/orm.py:75` | `OrmBase` | `id` (UUID) | 8 | `ingestion_run_id -> ingestion_runs.id`, `source_id -> source_registry.id` | None | `id`, `ingestion_run_id`, `source_id`, `lane`, `payload_hash`, `ingested_at`, `source_hash` (unique in ORM) |
| 4 | `normalized_records` | `models/orm.py:106` | `OrmBase` | `id` (UUID) | 12 | `raw_event_id -> raw_events.id` (unique) | None | `id`, `detected_language`, `normalized_timestamp` |
| 5 | `canonical_events` | `models/orm.py:128` | `OrmBase` | `id` (UUID) | 16 | None | None | `id`, `district_code`, `department_code`, `status`, `verification_status`, `first_detected_at` |
| 6 | `event_source_links` | `models/orm.py:157` | `OrmBase` | `id` (UUID) | 6 | `canonical_event_id -> canonical_events.id`, `normalized_record_id -> normalized_records.id` | `canonical_event_id, normalized_record_id` | `id`, `canonical_event_id`, `normalized_record_id`, `event_source_unique` |
| 7 | `binding_decisions` | `models/orm.py:181` | `OrmBase` | `id` (UUID) | 8 | `normalized_record_id -> normalized_records.id`, `canonical_event_id -> canonical_events.id` | None | `id`, `normalized_record_id`, `canonical_event_id`, `decision_type`, `decided_at` |
| 8 | `fact_check_tickets` | `models/orm.py:205` | `OrmBase` | `id` (UUID) | 12 | `canonical_event_id -> canonical_events.id` | None | `id`, `canonical_event_id`, `is_rumor`, `event_timestamp`, `refuted_within_sla_90m`, `status` |
| 9 | `pillar_score_snapshots` | `models/orm.py:228` | `OrmBase` | `id` (UUID) | 13 | None | None | `id`, `window_start`, `window_end`, `district_id`, `district_name`, `created_at` |
| 10 | `human_review_actions` | `models/orm.py:248` | `OrmBase` | `id` (UUID) | 10 | None | None | `id`, `entity_type, entity_id`, `role`, `created_at` |
| 11 | `outbox_events` | `models/orm.py:266` | `OrmBase` | `id` (UUID) | 10 | None | None | `id`, `aggregate_type, aggregate_id`, `status`, `status, created_at` |
| 12 | `divisions` | `models/orm.py:290` | `OrmBase` | `division_code` (str) | 8 | None | `name_en`, `name_mr` | None |
| 13 | `districts` | `models/orm.py:303` | `OrmBase` | `district_code` (str) | 12 | None | `name_en`, `name_mr` | `division_code` |
| 14 | `district_aliases` | `models/orm.py:320` | `OrmBase` | `alias_id` (int) | 6 | None | `alias_text` | `district_code` |
| 15 | `district_adjacency` | `models/orm.py:333` | `OrmBase` | `adjacency_id` (int) | 7 | None | None | `district_a`, `district_b` |
| 16 | `departments` | `models/orm.py:347` | `OrmBase` | `department_code` (str) | 7 | None | `name_en`, `name_mr` | None |
| 17 | `information_offices` | `models/orm.py:359` | `OrmBase` | `office_id` (UUID) | 12 | None | `office_code` | `division_code`, `district_code` |
| 18 | `users` | `models/orm.py:376` | `OrmBase` | `user_id` (UUID) | 14 | None | `username`, `email` | `role` |
| 19 | `report_parameters` | `models/orm.py:395` | `OrmBase` | `param_code` (str) | 16 | None | `sheet_column_index` | None |
| 20 | `report_periods` | `models/orm.py:416` | `OrmBase` | `period_id` (UUID) | 7 | None | `label` | None |
| 21 | `report_submissions` | `models/orm.py:430` | `OrmBase` | `submission_id` (UUID) | 11 | `period_id -> report_periods.period_id`, `office_id -> information_offices.office_id` | None | `period_id`, `office_id` |
| 22 | `report_entries` | `models/orm.py:446` | `OrmBase` | `entry_id` (UUID) | 12 | `submission_id -> report_submissions.submission_id`, `param_code -> report_parameters.param_code` | None | `submission_id`, `param_code` |
| 23 | `entry_social_metrics` | `models/orm.py:463` | `OrmBase` | `id` (UUID) | 8 | `entry_id -> report_entries.entry_id` | None | `entry_id` |
| 24 | `scoring_config_versions` | `models/orm.py:478` | `OrmBase` | `version` (int) | 6 | None | None | None |
| 25 | `agent_runs` | `models/orm.py:491` | `OrmBase` | `id` (UUID) | 12 | None | None | `id`, `principal_id`, `created_at` |
| 26 | `agent_tool_calls` | `models/orm.py:511` | `OrmBase` | `id` (UUID) | 7 | `run_id -> agent_runs.id` | None | `id`, `run_id`, `tool_name` |
| 27 | `copilot_feedback` | `models/orm.py:526` | `OrmBase` | `id` (UUID) | 6 | None | None | `id`, `run_id`, `principal_id` |
| 28 | `district_positions` | `models/orm.py:540` | `OrmBase` | `id` (str) | 12 | None | None | `district_code`, `category` |
| 29 | `scheme_hoardings` | `models/orm.py:561` | `OrmBase` | `id` (str) | 17 | None | None | `district_code`, `department_code` |
| 30 | `clippings` | `models/orm.py:587` | `OrmBase` | `id` (str) | 11 | None | None | `district_code` |
| 31 | `social_posts` | `models/orm.py:607` | `OrmBase` | `id` (str) | 10 | None | None | `district_code` |
| 32 | `tv_clips` | `models/orm.py:626` | `OrmBase` | `id` (str) | 10 | None | None | `district_code` |
| 33 | `ticker_items` | `models/orm.py:645` | `OrmBase` | `id` (str) | 8 | None | None | None |
| 34 | `webauthn_credentials` | `models/orm.py:662` | `OrmBase` | `id` (str) | 9 | None | `credential_id` | `credential_id`, `user_id` |
| 35 | `transcript_segments` | `models/orm.py:680` | `OrmBase` | `id` (str) | 10 | None | None | `stream_id` |
| 36 | `extracted_entities` | `models/orm.py:699` | `OrmBase` | `id` (str) | 6 | None | None | `name`, `category`, `canonical_id` |
| 37 | `entity_mentions` | `models/orm.py:714` | `OrmBase` | `id` (str) | 9 | `entity_id -> extracted_entities.id` | None | `entity_id`, `source_table, source_id`, `district_code` |
| 38 | `extracted_relations` | `models/orm.py:732` | `OrmBase` | `id` (str) | 9 | `source_entity_id -> extracted_entities.id`, `target_entity_id -> extracted_entities.id` | None | `source_entity_id`, `target_entity_id`, `relation_type` |
| 39 | `extraction_checkpoints` | `models/orm.py:750` | `OrmBase` | `source_table` (str) | 5 | None | None | None |
| 40 | `media_events` | `db/models.py:9` | `DbBase` | `record_id` (str) | 8 | None | None | `record_id`, `district`, `event_type` |

---

## 4. ORM-to-Alembic Forensic Comparison

### 4.1 Existing Migrated Tables (26 Tables)
The following 26 tables are created across revisions `001` to `004`:

1. **Revision `001_initial_schema.py` (11 tables):**
   `source_registry`, `ingestion_runs`, `raw_events`, `normalized_records`, `canonical_events`, `event_source_links`, `binding_decisions`, `fact_check_tickets`, `pillar_score_snapshots`, `human_review_actions`, `outbox_events`.
2. **Revision `002_copilot_audit.py` (3 tables):**
   `agent_runs`, `agent_tool_calls`, `copilot_feedback`.
3. **Revision `003_meeting_changes_foundation.py` (8 tables):**
   `district_positions`, `scheme_hoardings`, `clippings`, `social_posts`, `tv_clips`, `ticker_items`, `webauthn_credentials`, `transcript_segments`.
4. **Revision `004_text_search_and_extraction.py` (4 tables):**
   `extracted_entities`, `entity_mentions`, `extracted_relations`, `extraction_checkpoints`.

---

### 4.2 Exact Missing Tables (14 Tables Total)

The previous audit reported: *"13 missing domain tables and media_events"*.  
**Forensic Verification:** That statement is mathematically and architecturally exact:
- **13 core domain tables** are in `backend/src/eureka/models/orm.py` under `OrmBase`.
- **1 table (`media_events`)** is in `backend/src/eureka/db/models.py` under `DbBase`.
- $13 + 1 = \mathbf{14\text{ missing tables}}$.

```
+----------------------------------------------------------------------------------------------------+
|                                    14 MISSING TABLES SPECIFICATION                                 |
+----+--------------------------+-----------------------+---------------------+----------------------+
| #  | Table Name               | Base Module           | Primary Key         | Dependent On         |
+----+--------------------------+-----------------------+---------------------+----------------------+
| 1  | divisions                | eureka.models.orm     | division_code       | None (Root lookup)   |
| 2  | districts                | eureka.models.orm     | district_code       | divisions (logical)  |
| 3  | district_aliases         | eureka.models.orm     | alias_id            | districts (logical)  |
| 4  | district_adjacency       | eureka.models.orm     | adjacency_id        | districts (logical)  |
| 5  | departments              | eureka.models.orm     | department_code     | None (Root lookup)   |
| 6  | information_offices      | eureka.models.orm     | office_id           | districts (logical)  |
| 7  | users                    | eureka.models.orm     | user_id             | None (Auth root)     |
| 8  | report_parameters        | eureka.models.orm     | param_code          | None (Root config)   |
| 9  | report_periods           | eureka.models.orm     | period_id           | None (Root timeline) |
| 10 | report_submissions       | eureka.models.orm     | submission_id       | report_periods, info |
| 11 | report_entries           | eureka.models.orm     | entry_id            | report_submissions,  |
|    |                          |                       |                     | report_parameters    |
| 12 | entry_social_metrics     | eureka.models.orm     | id                  | report_entries       |
| 13 | scoring_config_versions  | eureka.models.orm     | version             | None (Root config)   |
| 14 | media_events             | eureka.db.models      | record_id           | None (High volume)   |
+----+--------------------------+-----------------------+---------------------+----------------------+
```

---

### 4.3 Missing Columns & Schema Discrepancies within Existing Tables

#### Discrepancy 1: `pillar_score_snapshots` Missing Columns (P0 Critical Drift)
- In `backend/src/eureka/models/orm.py` (lines 235–236):
  ```python
  district_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, index=True)
  district_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
  ```
- In `backend/alembic/versions/001_initial_schema.py` (lines 169–185):
  Neither `district_id` nor `district_name` was defined.
- **Runtime Failure Risk:** When the scoring engine or copilot queries `pillar_score_snapshots.district_id` against an Alembic-migrated database, PostgreSQL raises:
  `psycopg2.errors.UndefinedColumn: column pillar_score_snapshots.district_id does not exist`.

#### Discrepancy 2: `raw_events` Index Uniqueness Drift (P1 Data Integrity)
- In `backend/src/eureka/models/orm.py` (line 102):
  ```python
  Index("ix_raw_events_source_hash", "source_id", "payload_hash", unique=True)
  ```
- In `backend/alembic/versions/001_initial_schema.py` (line 69):
  ```python
  op.create_index('ix_raw_events_source_hash', 'raw_events', ['source_id', 'payload_hash'])
  ```
  Omitted `unique=True`.
- **Runtime Failure Risk:** In an Alembic-built database, duplicate payload hashes can be inserted into `raw_events`. In an ORM-built database (`create_all`), duplicates throw `IntegrityError`.

#### Discrepancy 3: Index Name Semantic Aliasing (P2 Documentation / Introspection)
Alembic migration `001` explicitly defined abbreviated index names, whereas SQLAlchemy's `mapped_column(..., index=True)` generated standard verbose index names:
- `ix_canonical_events_district` vs `ix_canonical_events_district_code`
- `ix_canonical_events_dept` vs `ix_canonical_events_department_code`
- `ix_canonical_events_verification` vs `ix_canonical_events_verification_status`
- `ix_canonical_events_first_detected` vs `ix_canonical_events_first_detected_at`
- `ix_fact_check_tickets_canonical_id` vs `ix_fact_check_tickets_canonical_event_id`
- `ix_fact_check_tickets_event_ts` vs `ix_fact_check_tickets_event_timestamp`
- `ix_fact_check_tickets_sla` vs `ix_fact_check_tickets_refuted_within_sla_90m`
- `ix_normalized_records_lang` vs `ix_normalized_records_detected_language`
- `ix_normalized_records_timestamp` vs `ix_normalized_records_normalized_timestamp`
- `ix_human_review_entity` vs `ix_human_review_actions_entity_type` + `entity_id`

---

## 5. Dependency Graph and Creation Order

The 14 missing tables have well-defined, acyclic dependency hierarchies. None of the missing tables depend on the 26 existing tables, and none of the 26 existing tables have physical foreign keys targeting the missing tables.

```mermaid
flowchart TD
    subgraph Level0 ["Level 0: Independent Root Entities"]
        DIV["divisions"]
        DEP["departments"]
        USR["users"]
        RPP["report_parameters"]
        RPR["report_periods"]
        SCV["scoring_config_versions"]
        MEV["media_events"]
    end

    subgraph Level1 ["Level 1: First-Tier Geographic & Office Nodes"]
        DIST["districts"]
        INFO["information_offices"]
        DADJ["district_adjacency"]
        DALI["district_aliases"]
        DIV -.->|logical division_code| DIST
        DIV -.->|logical division_code| INFO
        DIST -.->|logical district_code| DADJ
        DIST -.->|logical district_code| DALI
        DIST -.->|logical district_code| INFO
    end

    subgraph Level2 ["Level 2: Submissions Lifecycle"]
        RSUB["report_submissions"]
        RPR -->|FK: period_id| RSUB
        INFO -->|FK: office_id| RSUB
    end

    subgraph Level3 ["Level 3: Report Entries"]
        RENT["report_entries"]
        RSUB -->|FK: submission_id CASCADE| RENT
        RPP -->|FK: param_code| RENT
    end

    subgraph Level4 ["Level 4: Social Metrics Rollup"]
        ESM["entry_social_metrics"]
        RENT -->|FK: entry_id CASCADE| ESM
    end
```

### Exact DDL Creation Sequence for Missing Objects:
1. `divisions`
2. `districts`
3. `district_aliases`
4. `district_adjacency`
5. `departments`
6. `information_offices`
7. `users`
8. `scoring_config_versions`
9. `media_events`
10. `report_parameters`
11. `report_periods`
12. `report_submissions` (Foreign keys to `report_periods`, `information_offices`)
13. `report_entries` (Foreign keys to `report_submissions`, `report_parameters`)
14. `entry_social_metrics` (Foreign key to `report_entries`)

---

## 6. Migration 004 Failure Analysis

### 6.1 Exact Trigger Mechanism
In `backend/alembic/versions/004_text_search_and_extraction.py`:
- Lines 96–103:
  ```python
  # media_events
  op.execute("""
      CREATE INDEX IF NOT EXISTS ix_media_events_fts 
      ON media_events USING gin (to_tsvector('simple', coalesce(english_content, '')));
  """)
  op.execute("""
      CREATE INDEX IF NOT EXISTS ix_media_events_trgm 
      ON media_events USING gin (english_content gin_trgm_ops);
  """)
  ```

### 6.2 PostgreSQL Execution Trace on Clean Database
When `alembic upgrade head` is executed against an uninitialized PostgreSQL 16 database:
1. `001_initial_schema.py` executes successfully (11 tables created).
2. `002_copilot_audit.py` executes successfully (3 tables created).
3. `003_meeting_changes_foundation.py` executes successfully (8 tables created).
4. `004_text_search_and_extraction.py` begins:
   - Line 33: `CREATE EXTENSION IF NOT EXISTS pg_trgm;` (Success).
   - Lines 36–91: Creates `extracted_entities`, `entity_mentions`, `extracted_relations`, `extraction_checkpoints` (Success).
   - Line 96: Executes `CREATE INDEX IF NOT EXISTS ix_media_events_fts ON media_events ...`
   - **FATAL ERROR:**
     ```
     psycopg2.errors.UndefinedTable: relation "media_events" does not exist
     LINE 2: ON media_events USING gin (to_tsvector('simple', ...
                ^
     FAILED: 004_text_search_and_extraction.py: Relation "media_events" does not exist.
     ```
5. **Alembic State Consequence:** The transaction rolls back. `alembic_version` remains stamped at `003_meeting_changes_foundation`. Migration to `head` is impossible without prior existence of `media_events`.

---

## 7. Initialization Script Analysis (`init_databases.py`)

### 7.1 Script Execution Flow
In `backend/scripts/init_databases.py` (lines 177–210):
```python
# 1. Create all 11 core EUREKA tables + media_events
Base.metadata.create_all(bind=engine)
MediaEvent.metadata.create_all(bind=engine)

# 2. If PostgreSQL, also ensure SAVI intelligence_master exists
if "postgres" in engine.dialect.name:
    conn.execute(text("CREATE TABLE IF NOT EXISTS intelligence_master (...)"))
    conn.execute(text("CREATE MATERIALIZED VIEW IF NOT EXISTS mv_top_impact_intelligence AS (...)"))
```

### 7.2 Why SQLite Worked While Alembic Fails
1. `init_databases.py` imports `eureka.models.orm.Base` (which contains 39 tables) and `eureka.db.models.MediaEvent` (which contains `media_events`).
2. Calling `create_all()` directly on both metadata objects bypassed Alembic completely and created all tables simultaneously.
3. In `eureka_db.db`, this resulted in **25 populated tables** (the 11 original tables + 14 missing tables; migrations 002–004 were added later).
4. **The Alembic Disconnect:** Because `init_databases.py` never interacted with Alembic, the table `alembic_version` was never created.
5. If an operator runs `init_databases.py` and then tries `alembic upgrade head`, Alembic fails immediately on `001` with:
   `relation "source_registry" already exists`.
6. If an operator runs `alembic upgrade head` first on a fresh database, it crashes at `004` on `media_events`.

---

## 8. Migration Design Evaluation & Trade-Off Matrix

We evaluated three potential strategies for reconciling the database schema on the Linux Mint target server:

```
+----------------------------------------------------------------------------------------------------+
|                                    MIGRATION STRATEGY TRADE-OFF MATRIX                             |
+--------------------------+-----------------------+----------------------+--------------------------+
| Evaluation Criteria      | Strategy 1: Forward   | Strategy 2: In-Place | Strategy 3: Unified V2   |
|                          | Migration 005 Only    | Repair of 001/004    | Clean Baseline (Target)  |
+--------------------------+-----------------------+----------------------+--------------------------+
| Modifies Existing Files? | NO (0 files changed)  | YES (Modifies 001/004)| NO (Creates v2 branch)   |
| Clean DB Success?        | **FAILS at 004**      | **PASSES**           | **PASSES**               |
| Production Re-apply Risk | Zero on existing DB   | High (hash conflict) | Zero (Fresh deployment)  |
| Migration History Kept?  | Preserved             | Rewritten            | Preserved on legacy br   |
| Recommended for Mint?    | Not viable alone      | Conditional          | **RECOMMENDED**          |
+--------------------------+-----------------------+----------------------+--------------------------+
```

### Forensic Analysis of the Strategies

#### Strategy 1: Forward Migration 005 Alone (FLAWED)
- *Mechanism:* Create `005_harmonize_all_domain_models.py` leaving `001`–`004` unchanged.
- *Fatal Flaw:* A forward migration 005 cannot fix the clean database failure because `004` crashes **before** `005` can ever be reached.

#### Strategy 2: Pre-Create / Tolerant Forward Migration Chain (VIABLE IN FORWARD MODE)
- *Mechanism:*
  - In `004_text_search_and_extraction.py`, modify line 96 to guard against missing `media_events`:
    `CREATE TABLE IF NOT EXISTS media_events (...);` before creating the GIN index.
  - Add `005_harmonize_all_domain_models.py` to add the remaining 13 tables and missing `pillar_score_snapshots` columns.
- *Trade-off:* Requires editing `004`, which alters migration hash if git-tracked. However, since no production server currently runs `004` (only local dev PC with stopped Docker), this rewrite is technically safe if approved by the team.

#### Strategy 3: Clean Greenfield Baseline for Linux Mint (STRONGEST ARCHITECTURAL DESIGN)
- *Mechanism:*
  - For the dedicated Linux Mint server deployment, establish a clean consolidated baseline migration (`001_eureka_v2_baseline.py`) on a release branch, capturing all 40 tables in exact topological order, with all foreign keys, unique constraints, and FTS indexes in place.
  - Or alternatively, use a 2-step initialization script:
    1. Run `python scripts/init_databases.py` (which creates all 40 tables + indexes natively via SQLAlchemy).
    2. Run `alembic stamp head` to synchronize Alembic's version pointer to the latest revision.
- *Trade-off:* Preserves exact developer workflows while guaranteeing zero Alembic failures during Linux Mint provisioning.

---

## 9. Exact PostgreSQL 16 Validation Commands

The following commands must be executed on the Linux Mint server during migration staging to forensically verify complete schema reconciliation:

```bash
# 1. Connect to PostgreSQL 16 on Linux Mint
psql -U eureka_user -h 127.0.0.1 -d eureka_master

# 2. Verify all extensions are active
SELECT extname, extversion FROM pg_extension WHERE extname IN ('uuid-ossp', 'pg_trgm');
-- Expected: Both uuid-ossp and pg_trgm present.

# 3. Verify exactly 40 user tables exist in public schema
SELECT count(*) AS total_tables 
FROM information_schema.tables 
WHERE table_schema = 'public' AND table_type = 'BASE TABLE';
-- Expected count: 40 (or 41 if intelligence_master is included).

# 4. Verify all 14 previously missing tables exist
SELECT table_name 
FROM information_schema.tables 
WHERE table_schema = 'public' 
  AND table_name IN (
    'divisions', 'districts', 'district_aliases', 'district_adjacency',
    'departments', 'information_offices', 'users', 'report_parameters',
    'report_periods', 'report_submissions', 'report_entries',
    'entry_social_metrics', 'scoring_config_versions', 'media_events'
  )
ORDER BY table_name;
-- Expected count: 14 rows returned.

# 5. Verify pillar_score_snapshots has district_id and district_name
SELECT column_name, data_type 
FROM information_schema.columns 
WHERE table_name = 'pillar_score_snapshots' 
  AND column_name IN ('district_id', 'district_name');
-- Expected: 2 rows returned (district_id integer, district_name character varying).

# 6. Verify GIN FTS & Trigram indexes on media_events
SELECT indexname, indexdef 
FROM pg_indexes 
WHERE tablename = 'media_events' AND indexname LIKE 'ix_media_events_%';
-- Expected: ix_media_events_fts and ix_media_events_trgm present.

# 7. Verify Alembic Version Stamp
SELECT version_num FROM alembic_version;
-- Expected: Matches latest target revision without pending unapplied migrations.
```

---

## 10. Risks and Unresolved Questions

1. **`intelligence_master` Lifecycle:**
   - Table `intelligence_master` exists in `savi_query_store.db` and is created by raw SQL in `init_databases.py`, but has no SQLAlchemy model in `backend/src/eureka/models/orm.py`.
   - *Question for Operator:* Should `intelligence_master` be permanently retired, or must it be preserved in PostgreSQL 16 for legacy SAVI compatibility?
2. **`district_adjacency` Table Name Discrepancy:**
   - Model `DistrictAdjacency` defines `__tablename__ = "district_adjacency"` (singular).
   - Some documentation files refer to it as `district_adjacencies` (plural).
   - *Confirmation:* The database table name is verified as `district_adjacency` (singular).
3. **Primary Key UUID Generation:**
   - Models using `UUIDPrimaryKeyMixin` default to Python-side `uuid.uuid4`.
   - In PostgreSQL 16, adding `server_default=sa.text('gen_random_uuid()')` or `uuid_generate_v4()` prevents NULL inserts from external SQL clients.
   - *Recommendation:* Incorporate database-level UUID default generation in the migration repair.

---

## 11. Final Reconciliation Summary

| Metric | Verified Count | Explanation |
| :--- | :-: | :--- |
| **OrmBase Tables** | **39** | Declared across `backend/src/eureka/models/orm.py`. |
| **DbBase Tables** | **1** | Declared in `backend/src/eureka/db/models.py` (`media_events`). |
| **Total SQLAlchemy Tables** | **40** | Authoritative active schema across all Python models. |
| **Alembic Migrated Tables (001–004)** | **26** | Covered in existing migration scripts. |
| **Missing Domain Tables** | **13** | Defined in `orm.py`, never included in Alembic revisions. |
| **Missing High-Throughput Tables** | **1** | `media_events`, isolated in `db/models.py` and excluded from Alembic. |
| **Total Missing from Alembic** | **14** | $13\text{ domain} + 1\text{ high-throughput} = 14\text{ total missing}$. |
| **Previous Audit Discrepancy Reconciliation** | Resolved | The audit note "13 missing domain tables and media_events" was exact: 13 domain entities + 1 reporting entity = 14 missing tables. |

---
*End of Reconciliation Report `EUREKA-RECON-2026-001`. STOPPED prior to implementation.*
