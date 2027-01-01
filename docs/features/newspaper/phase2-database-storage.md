# Project EUREKA — Phase 2: Newspaper Database & Storage Foundation (`phase2-database-storage.md`)

**Branch:** `feature/newspaper-ingestion-ocr` (at `0d576ab`, zero commits/pushes)\
**Subsystem Location:** [backend/src/eureka/newspaper/](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper)\
**Migration Head:** `007_newspaper_foundation` (`down_revision = '006_reconcile_ownership'`)\
**Phase Status:** **COMPLETE** *(All four verification levels — L1 unit/model, L2 PostgreSQL 16 (`5433`) migration/constraints/`pg_trgm`/storage, L3 E2E persistence/retrieval workflow, and L4 full 28-file regression + repository integrity — passed cleanly. Phase 1 real-world Marathi OCR benchmark remains **OPEN / BLOCKED** independently; no production OCR engine selected.)*\
**Date:** 2026-12-13

---

## 1. Phase Boundary & Relationship to Phases 0 and 1

- **Phase 0:** Confirmed **COMPLETE WITH APPROVED ENVIRONMENTAL EXCEPTION** (`P0-L2-02` Docker `api` image build TLS failure on `ghcr.io` preserved unchanged).
- **Phase 1 Status Clarity:**
  - *Completed:* Benchmark harness infrastructure (`backend/benchmarks/newspaper_ocr/`) and synthetic integration checks (`22 passed, 1 skipped` across Python `3.11` & `3.12` isolated runtimes + synthetic Devanagari L2 probes).
  - *Pending / Blocked:* Real-world Marathi OCR accuracy evaluation on authorized Page A/B/C broadsheets and verified reference transcriptions (`phase1-ocr-benchmark.md` remains open and unaltered in its factual results).
- **Phase 2 Scope Executed:** Configuration flag & safe defaults, 4 SQLAlchemy ORM models under shared `Base`, additive Alembic migration `007_newspaper_foundation`, private filesystem asset storage abstraction, repository persistence + orphan cleanup, and PostgreSQL 16 verification on disposable port `5433`. Zero OCR libraries were added to `backend/requirements.txt` or `uv.lock`, and zero production ingestion adapters, Celery workers, FastAPI routes, or MCC UI edits were introduced.

---

## 2. Configuration Additions (`config.py`)

Added cleanly to [Settings](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/config.py#L114-L140):

| Setting | Default | Purpose | Safety Behavior |
|---|---|---|---|
| `NEWSPAPER_PIPELINE_ENABLED` | `False` | Feature flag gating all mutating Newspaper storage/repository operations | Disabled by default; `require_newspaper_pipeline_enabled()` fails closed (`NewspaperPipelineDisabledError`) when `False` |
| `NEWSPAPER_STORAGE_ROOT` | `./var/newspaper_assets` | Private filesystem root outside public web roots (`/var/` ignored in `backend/.gitignore`) | Invalid/blank storage root when `NEWSPAPER_PIPELINE_ENABLED=False` never crashes core `Settings()` / EUREKA startup |
| `NEWSPAPER_OCR_LEASE_SECONDS` | `300` | Default lease TTL (seconds) for Phase 4 worker claims | Checked (`>= 30`) by `newspaper_is_configured_safely` |
| `NEWSPAPER_OCR_MAX_ATTEMPTS` | `3` | Bounded retry threshold before terminal `FAILED` | Checked (`>= 1`) by `newspaper_is_configured_safely` |

---

## 3. Database Schema & Additive Migration (`007_newspaper_foundation`)

Implemented in [models.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/models.py) (reusing `Base`, `UUIDPrimaryKeyMixin`, `TimestampMixin`), re-exported via [models/\_\_init\_\_.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/models/__init__.py), and migrated via [007_newspaper_foundation.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/alembic/versions/007_newspaper_foundation.py):

| Table | Key Columns | Constraints & Indexes | Purpose |
|---|---|---|---|
| `newspaper_publications` | `id` (UUID PK), `code`, `display_name`, `language`, `is_active`, timestamps | Unique index `ix_newspaper_publications_code`; `ix_newspaper_publications_is_active` | Canonical publication catalog |
| `newspaper_editions` | `id`, `publication_id` (`FK RESTRICT`), `edition_code`, `publish_date`, `source_type`, `source_reference`, `original_asset_key`, `original_sha256`, `expected_page_count`, `status`, `metadata_json` (JSONB), `last_error`, timestamps | `uq_newspaper_editions_pub_edition_date` `(publication_id, edition_code, publish_date)`; `ck_newspaper_editions_page_count_pos`; `ix_newspaper_editions_pub_date` | Edition provenance, logical uniqueness, & original package SHA-256 |
| `newspaper_pages` | `id`, `edition_id` (`FK CASCADE`), `page_number`, `rendered_image_key`, `rendered_image_sha256`, `ocr_text`, `extraction_method`, `ocr_engine`, `ocr_model_version`, `confidence`, `status`, `attempt_count`, `claimed_at`, `worker_id`, `claim_token`, `lease_expires_at`, `last_error`, timestamps | `uq_newspaper_pages_edition_page` `(edition_id, page_number)`; `ck_newspaper_pages_page_num_pos`; `ck_newspaper_pages_attempt_nonneg`; `ix_newspaper_pages_status_lease`; raw PostgreSQL GIN `ix_newspaper_pages_ocr_text_trgm` (`gin_trgm_ops`) | Engine-neutral extraction/OCR output, lease state, & typo-tolerant `pg_trgm` indexing |
| `newspaper_job_outbox` | `id`, `edition_id` (`FK CASCADE`), `page_id` (`FK CASCADE`), `job_type`, `payload` (JSONB), `status`, `attempts`, `available_at`, `dispatched_at`, `celery_task_id`, `processed_at`, `last_error`, timestamps | `ck_newspaper_job_outbox_attempts_nonneg`; `ix_newspaper_job_outbox_dispatch_poll` `(status, available_at, created_at)` | Dedicated operational OCR dispatch queue (100% isolated from Neo4j `outbox_events`) |

### Migration Ownership & Compatibility Notes
- **Historical migrations `001`–`006` preserved unmodified.**
- **Existing extension preservation:** `007_newspaper_foundation` checks `pg_extension` before creating `pg_trgm` so it never overrides `004`'s extension claim.
- **GIN Index Protection:** `ix_newspaper_pages_ocr_text_trgm` is registered in `INTENTIONAL_RAW_GIN_INDEXES` ([db_resolution.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/db_resolution.py#L45-L60)); `compare_metadata` detects **0** missing tables and **0** dropped GIN indexes.
- **Authorized vs Zero-Drop Downgrade Verified:** Downgrading `007 -> 006` without a signed token preserves all 4 tables (`DOWNGRADE_PRESERVE`); downgrading with a valid HMAC token targeting `006_reconcile_ownership` cleanly drops all 4 tables + trigram index and re-upgrades idempotently (`test_l2_disposable_downgrade_zero_drop_and_authorized_downgrade_cycle`).
- **Existing Migration Test Expectations Updated Minimally:** Four pre-existing head/count lines in [test_alembic_migrations.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/tests/test_alembic_migrations.py#L161-L266) were updated from `006_reconcile_ownership` / `40` tables to `007_newspaper_foundation` / `44` tables (with `test_t01` explicitly testing `005 -> 006` then restoring `head`) so the suite validates the real `007` schema across all 38 tests.

---

## 4. Private Storage Abstraction ([storage.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/storage.py))

- `LocalNewspaperStorage` stores originals (`originals/...`) and rendered pages (`pages/...`) atomically via `fsync` + `os.replace` outside any public static folder.
- `validate_asset_key()` rejects path traversal (`..`), backslashes (`\`), colons, leading `/`, null bytes, unknown root categories, and disallowed extensions.
- `store_bytes()` and `read_bytes(..., expected_sha256=...)` enforce SHA-256 verification (`StorageIntegrityError` on mismatch).
- `persist_edition_bundle_with_assets()` automatically invokes `storage.cleanup_orphans(written_keys)` if any DB flush/constraint failure aborts registration.

---

## 5. Production Dependency & Licensing Review (Section 7 Gate)

Inspected directly via `importlib.metadata` against isolated `venv311` packages before introducing any PDF/OCR library into `backend/requirements.txt`:

| Package (Benchmark Version) | Verified License | Deployment Implication for EUREKA | Decision |
|---|---|---|---|
| `pymupdf` (`2.2`) | **Dual Licensed — GNU AFFERO GPL 3.0 or Artifex Commercial License** | Network-served AGPL-3.0 triggers copyleft source disclosure unless Artifex Commercial licensing is approved | **Deferred:** Do not add to `backend/requirements.txt` without legal/procurement sign-off OR switch Phase 3/4 renderer to permissive `pypdfium2` |
| `pypdfium2` (`5.15.2`) | `BSD-3-Clause, Apache-2.0` | Permissive alternative for PDF rendering if PyMuPDF commercial license is not procured | Candidate noted for Phase 3/4 review |
| `paddleocr` (`3.4.1`) / `paddlepaddle` (`3.3.1`) / `paddlex` (`3.4.3`) | `Apache-2.0` | Permissive open source | Allowed pending Phase 1 L3 accuracy winner |
| `pytesseract` (`0.3.13`) / `tesseract-ocr` (`5.5.0`) | `Apache-2.0` | Permissive open source | Allowed pending Phase 1 L3 accuracy winner |

`backend/requirements.txt`, `backend/pyproject.toml`, and `backend/uv.lock` remain untouched in Phase 2.

---

## 6. Four-Level Verification Record

All PostgreSQL integration tests ran strictly against the isolated disposable PostgreSQL 16 container on **port `5433`** (`eureka_migration_disposable`); Windows local PostgreSQL on port `5432` was never accessed.

| Test ID | Level | Test Objective | Command / Procedure | Expected Result | Actual Result | Status |
|---|---|---|---|---|---|---|
| `P2-L1-01` | Level 1 | Settings feature flag, fault tolerance & ORM instantiation | `pytest backend/tests/test_newspaper_phase2.py -k "test_l1_"` | `NEWSPAPER_PIPELINE_ENABLED` defaults `False`; invalid disabled env does not crash `Settings()`; unsafe keys rejected; SHA-256 & orphan cleanup pass | All 5 L1 tests passed (`test_l1_*` in `task-640`) | **PASS** |
| `P2-L2-01` | Level 2 | Disposable PG16 `5433` schema, ownership ledger, `pg_trgm` & outbox indexes | `pytest test_newspaper_phase2.py::test_l2_postgresql_schema_ownership_indexes_and_pg_trgm` on PG16 `5433` | All 4 tables claimed in `007_newspaper_foundation`; `pg_trgm` active; GIN index `ix_newspaper_pages_ocr_text_trgm` & `ix_newspaper_job_outbox_dispatch_poll` present | Passed (`task-640`) | **PASS** |
| `P2-L2-02` | Level 2 | Zero-drop default vs signed-token downgrade & re-upgrade cycle | `test_l2_disposable_downgrade_zero_drop_and_authorized_downgrade_cycle` on PG16 `5433` | Unauth downgrade preserves tables; authorized downgrade drops all 4 tables; `upgrade head` restores `007_newspaper_foundation` cleanly | Passed (`task-640`) | **PASS** |
| `P2-L2-03` | Level 2 | FK, unique, check constraints & DB rollback orphan-file cleanup | `test_l2_postgresql_constraints_and_orphan_cleanup_on_rollback` on PG16 `5433` | Duplicate pub/edition, invalid FK, `expected_page_count=0`, `RESTRICT` delete fail cleanly; failed tx deletes written orphan files from storage | Passed (`task-640`) | **PASS** |
| `P2-L2-04` | Level 2 | Full 38-test Alembic ownership/safety/compare_metadata suite on `007` head | `pytest backend/tests/test_alembic_migrations.py -v` on PG16 `5433` | All 38 migration, zero-drop, T-01..T-21, and autogenerate GIN checks pass on `007_newspaper_foundation` | **38 passed, 0 failed** (`task-640`) | **PASS** |
| `P2-L3-01` | Level 3 | E2E Phase 2 persistence/retrieval workflow (`pub -> edition -> PDF -> pages -> PNGs -> outbox -> trigram search -> SHA read`) | `test_l3_l4_end_to_end_database_storage_workflow_and_isolation` on PG16 `5433` | Publication/edition/pages/outbox persist; private storage read matches SHA-256; trigram query retrieves page | Passed (`task-640`) | **PASS** |
| `P2-L4-01` | Level 4 | Full 28-file backend regression (`QUAD`, `IRF`, `Neo4j outbox`, `Copilot`, `Foundation`, `Hermes`, `Security`, `Migrations`, `Phase 2`) | `Push-Location backend; ... .\.venv\Scripts\python.exe -m pytest tests\ -q --tb=short` (pinned to PG16 `5433`) | All non-opt-in backend tests pass with zero regressions; `outbox_events` count untouched; `celery_app` routes unchanged; feature disabled by default | **297 passed, 1 skipped** (`test_hermes_live_service_opt_in`), **0 failed** in `102.31s` (`task-667`) | **PASS** |
| `P2-L4-02` | Level 4 | Git working tree, `001`–`006` immutability, zero leaks & port `5432` protection | `git status`, `git diff backend/alembic/versions/` | Zero edits to `001`–`006`, frontend, Celery, or lockfiles; zero `.env`, PDF, PNG, or weight artifacts in Git | Verified clean | **PASS** |

---

## 7. Known Limitations & Recommended Phase 3 Scope

### Known Limitations
1. **Production OCR engine remains unselected (`Phase 1 L3` BLOCKED)** until authorized Marathi broadsheet samples (`Page A`, `Page B`, `Page C`) and manually verified reference transcriptions are supplied.
2. **PyMuPDF AGPL/Commercial licensing (`D10`)** must be resolved legally or substituted before Phase 3/4 production PDF parsing/rendering packages are added to `backend/requirements.txt`.
3. **No public endpoints, authentication integration, or OCR worker exist yet** (`NEWSPAPER_PIPELINE_ENABLED=false`, internal storage/repositories only).

### Recommended Phase 3 Scope (Awaiting Review & Explicit Approval)
- Define `EditionBundle`, `BaseNewspaperAdapter`, and `DirectUploadAdapter` (authorized PDF/ZIP validation, ZIP path-traversal & decompression limits, SHA-256 package registration, idempotent duplicate delivery handling).
- Enforce authorization & PyMuPDF/PDF-library licensing resolution before adding production PDF dependencies to `backend/requirements.txt`.
