# PROJECT EUREKA — PHASE 2 SCHEMA DRIFT & AUTOGENERATE CLASSIFICATION REPORT

**Document ID:** `EUREKA-DIFF-2026-001`  
**Date:** 2026-11-02  
**Target RDBMS:** PostgreSQL 16  
**Alembic Head:** `005_harmonize_domain_schema`  
**Classification Scope:** Comprehensive classification of all 85 differences reported by Alembic `compare_metadata` against PostgreSQL 16.  

---

## 1. Executive Summary

When running `alembic.autogenerate.compare_metadata` against a PostgreSQL 16 database migrated to head (`005_harmonize_domain_schema`) with `[Base.metadata, DbBase.metadata]`, Alembic reports **85 diff items**.

Crucially:
- **`add_table`: 0** (All 40 ORM tables are present in the database).
- **`remove_table`: 0** (No orphaned or unmapped tables exist in the authoritative database).
- **`add_column`: 0** (Zero missing columns across all tables).
- **`remove_column`: 0** (Zero extra columns across all tables).

The 85 differences consist exclusively of index representation differences (78 items), constraint representations (2 items), and column type representation discrepancies (2 items) between SQLAlchemy's Python-side metadata objects and PostgreSQL's native catalog.

---

## 2. Taxonomy of Differences

All 85 diff items fall into 5 distinct categories:

| Category | Classification | Diff Count | Description |
| :--- | :--- | :---: | :--- |
| **Category 1** | Unintentional ORM Redundancy | 14 | Redundant `index=True` on primary key `id` columns via `UUIDPrimaryKeyMixin` |
| **Category 2** | Expression-Index Representation (Intentional) | 10 | PostgreSQL-specific GIN text search and trigram indexes created via raw SQL |
| **Category 3** | Historical Naming Differences (Intentional) | 56 (28 pairs)| Abbreviated index names in migration 001/004 vs SQLAlchemy default names |
| **Category 4** | Type Mismatch in Legacy `MediaEvent` | 2 | `DbBase` model declared generic `String` / `DateTime` without timezone |
| **Category 5** | Historical Constraint vs Index Representation | 3 | `webauthn_credentials.credential_id` unique constraint vs unique index |
| **Total** | | **85** | |

---

## 3. Detailed Forensic Breakdown by Category

### Category 1: `UUIDPrimaryKeyMixin` Redundant Primary Key Indexes (14 Items)
- **Classification:** **Unintentional ORM Redundancy**
- **Affected Tables:** `agent_runs`, `agent_tool_calls`, `binding_decisions`, `canonical_events`, `copilot_feedback`, `event_source_links`, `fact_check_tickets`, `human_review_actions`, `ingestion_runs`, `normalized_records`, `outbox_events`, `pillar_score_snapshots`, `raw_events`, `source_registry`.
- **Alembic Diff Items:** `add_index ix_<table_name>_id` for all 14 tables.
- **Root Cause:** In [`backend/src/eureka/models/base.py#L31-L39`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/src/eureka/models/base.py#L31-L39):
  ```python
  class UUIDPrimaryKeyMixin:
      id: Mapped[uuid.UUID] = mapped_column(
          UUID(as_uuid=True),
          primary_key=True,
          default=uuid.uuid4,
          index=True,
      )
  ```
  In relational databases, declaring `primary_key=True` automatically creates an underlying unique B-tree index on the primary key column (`<table_name>_pkey`). Specifying `index=True` instructs SQLAlchemy that an explicit secondary index named `ix_<table_name>_id` is additionally desired. Migrations 001–003 correctly omitted this redundant index.
- **Impact:** PostgreSQL query execution is completely optimal because the primary key index (`<table_name>_pkey`) already exists. Adding a second B-tree index on the same column would waste disk space and write I/O.
- **Smallest Safe Remediation:** Remove `index=True` from `UUIDPrimaryKeyMixin` in `backend/src/eureka/models/base.py`. Primary keys remain fully indexed via their primary key constraints.

---

### Category 2: Expression GIN Indexes Created Through Raw SQL (10 Items)
- **Classification:** **Expression-Index Representation Difference (Intentional)**
- **Affected Objects:**
  1. `media_events`: `ix_media_events_fts`, `ix_media_events_trgm`
  2. `normalized_records`: `ix_normalized_records_fts`, `ix_normalized_records_trgm`
  3. `fact_check_tickets`: `ix_fact_check_tickets_fts`, `ix_fact_check_tickets_trgm`
  4. `clippings`: `ix_clippings_fts`, `ix_clippings_trgm`
  5. `transcript_segments`: `ix_transcript_segments_fts`, `ix_transcript_segments_trgm`
- **Alembic Diff Items:** `remove_index` for each of the 10 GIN indexes.
- **Root Cause:** Migration 004 created these indexes via raw SQL:
  ```sql
  CREATE INDEX IF NOT EXISTS ix_media_events_fts 
  ON media_events USING gin (to_tsvector('simple', coalesce(english_content, '')));
  CREATE INDEX IF NOT EXISTS ix_media_events_trgm 
  ON media_events USING gin (english_content gin_trgm_ops);
  ```
  SQLAlchemy's standard model definitions in `orm.py` do not specify PostgreSQL-specific expression indexes (`postgresql_using='gin'`, `postgresql_ops`). When Alembic compares the database against the ORM, it cannot locate these expressions in the Python metadata and flags them for deletion.
- **Schema Verification:** Verified active in PostgreSQL 16 via `pg_indexes`. They provide essential low-latency full-text search and Marathi/English fuzzy trigram matching for the DGIPR Command Center.
- **Action:** DO NOT DROP. In a future non-breaking enhancement, define `Index('ix_...', text(...), postgresql_using='gin')` in the ORM `__table_args__`.

---

### Category 3: Historical Index Naming Differences from Migration 001 (56 Items / 28 Pairs)
- **Classification:** **Historical Naming Difference (Intentional / Legacy Compatibility)**
- **Alembic Diff Items:** 28 `remove_index` (abbreviated DB name) + 28 `add_index` (canonical ORM name) pairs.
- **Comparison Table:**
  | Table | DB Index Name (Migration 001/004) | ORM Generated Index Name | Columns |
  | :--- | :--- | :--- | :--- |
  | `binding_decisions` | `ix_binding_decisions_canonical_id` | `ix_binding_decisions_canonical_event_id` | `canonical_event_id` |
  | `binding_decisions` | `ix_binding_decisions_record_id` | `ix_binding_decisions_normalized_record_id` | `normalized_record_id` |
  | `binding_decisions` | `ix_binding_decisions_type` | `ix_binding_decisions_decision_type` | `decision_type` |
  | `canonical_events` | `ix_canonical_events_dept` | `ix_canonical_events_department_code` | `department_code` |
  | `canonical_events` | `ix_canonical_events_district` | `ix_canonical_events_district_code` | `district_code` |
  | `canonical_events` | `ix_canonical_events_first_detected` | `ix_canonical_events_first_detected_at` | `first_detected_at` |
  | `canonical_events` | `ix_canonical_events_verification` | `ix_canonical_events_verification_status` | `verification_status` |
  | `event_source_links`| `ix_event_source_links_canonical_id`| `ix_event_source_links_canonical_event_id`| `canonical_event_id` |
  | `event_source_links`| `ix_event_source_links_record_id`| `ix_event_source_links_normalized_record_id`| `normalized_record_id` |
  | `fact_check_tickets`| `ix_fact_check_tickets_canonical_id`| `ix_fact_check_tickets_canonical_event_id`| `canonical_event_id` |
  | `fact_check_tickets`| `ix_fact_check_tickets_status` | `ix_fact_check_tickets_ticket_status` | `ticket_status` |
  | `human_review_actions`| `ix_human_review_actions_reviewer` | `ix_human_review_actions_reviewer_id` | `reviewer_id` |
  | `human_review_actions`| `ix_human_review_actions_ticket` | `ix_human_review_actions_ticket_id` | `ticket_id` |
  | `normalized_records`| `ix_normalized_records_lang` | `ix_normalized_records_detected_language` | `detected_language` |
  | `normalized_records`| `ix_normalized_records_timestamp` | `ix_normalized_records_normalized_timestamp` | `normalized_timestamp` |
  | `outbox_events` | `ix_outbox_events_aggregate` (composite) | `ix_outbox_events_aggregate_type`, `_aggregate_id` (single) | `(aggregate_type, aggregate_id)` |
  | `pillar_score_snapshots` | `ix_pillar_scores_window_start` | `ix_pillar_score_snapshots_window_start` | `window_start` |
  | `pillar_score_snapshots` | `ix_pillar_scores_window_end` | `ix_pillar_score_snapshots_window_end` | `window_end` |
  | `pillar_score_snapshots` | `ix_pillar_scores_created_at` | `ix_pillar_score_snapshots_created_at` | `created_at` |
  | `entity_mentions` | `ix_entity_mentions_district` | `ix_entity_mentions_district_code` | `district_code` |
  | `extracted_relations`| `ix_extracted_relations_source` | `ix_extracted_relations_source_entity_id` | `source_entity_id` |
  | `extracted_relations`| `ix_extracted_relations_target` | `ix_extracted_relations_target_entity_id` | `target_entity_id` |
  | `extracted_relations`| `ix_extracted_relations_type` | `ix_extracted_relations_relation_type` | `relation_type` |
- **Root Cause:** Migrations 001 and 004 created these indexes using shortened names (`ix_canonical_events_dept`) rather than the verbose attribute names. In the ORM, columns are declared with `index=True` without explicitly supplying `index_name`, prompting SQLAlchemy to construct `ix_<table_name>_<column_name>`.
- **Impact:** None. All target columns are covered by identical B-tree indexes. Renaming them during production migration introduces locking and transaction overhead with zero performance benefit.
- **Action:** Retain existing index names.

---

### Category 4: Type Mismatches in `media_events` (2 Items)
- **Classification:** **Type Mismatch (Unintentional Model Drift)**
- **Alembic Diff Items:**
  1. `change_type from TEXT() to String() on media_events.english_content`
  2. `change_type from TIMESTAMP(timezone=True) to DateTime() on media_events.event_timestamp`
- **Root Cause:** [`backend/src/eureka/db/models.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/src/eureka/db/models.py) defined `MediaEvent` originally for SQLite using `Column(String)` and `Column(DateTime)` without lengths or timezone flags:
  ```python
  class MediaEvent(Base):
      __tablename__ = "media_events"
      ...
      english_content = Column(String, nullable=True)
      event_timestamp = Column(DateTime)
  ```
  On PostgreSQL 16, migration 004 created `sa.Text()` (to support long-form press releases and trigram GIN indexing) and `sa.DateTime(timezone=True)` (to ensure UTC timestamp integrity).
- **Smallest Safe Remediation:** Align [`backend/src/eureka/db/models.py`](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/src/eureka/db/models.py) to match PostgreSQL:
  ```python
  from sqlalchemy import Boolean, Column, DateTime, Float, String, Text
  english_content = Column(Text, nullable=True)
  event_timestamp = Column(DateTime(timezone=True))
  ```

---

### Category 5: `webauthn_credentials` Unique Constraint vs Index (3 Items)
- **Classification:** **Historical Schema Representation Difference**
- **Alembic Diff Items:**
  1. `remove_constraint webauthn_credentials_credential_id_key`
  2. `remove_index ix_webauthn_credentials_credential_id`
  3. `add_index ix_webauthn_credentials_credential_id (unique=True)`
- **Root Cause:** Migration 003 created column `credential_id` with `unique=True` (which in PostgreSQL creates a table constraint `webauthn_credentials_credential_id_key`) and also issued `op.create_index('ix_webauthn_credentials_credential_id', 'webauthn_credentials', ['credential_id'])`. In the ORM model, it is mapped with `mapped_column(String(512), unique=True, index=True)`.
- **Impact:** None. Uniqueness on `credential_id` is strictly enforced.
- **Action:** Retain current representation.

---

## 4. Summary Table of Diff Resolutions

| Category | Count | Classification | Recommended Action |
| :--- | :---: | :--- | :--- |
| **`UUIDPrimaryKeyMixin` Redundant Index** | 14 | Unintentional ORM Redundancy | Remove `index=True` in `base.py` (future cleanup). |
| **Expression GIN Indexes** | 10 | Expression-Index (Intentional) | Preserve in database. Add to ORM `__table_args__`. |
| **Historical Index Names** | 56 | Historical Naming (Intentional) | Preserve existing names; zero functional impact. |
| **`media_events` Types** | 2 | Type Mismatch (Unintentional) | Update `backend/src/eureka/db/models.py` to `Text` & `tz=True`. |
| **`webauthn_credentials` Uniqueness** | 3 | Historical Constraint Representation | Preserve existing constraint & index. |
| **Total** | **85** | **100% Explained & Accounted For** | |
