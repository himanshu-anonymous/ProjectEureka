# Project EUREKA — Phase 4A: Newspaper Asynchronous Processing Foundation (`phase4a-worker-foundation.md`)

**Branch:** `feature/newspaper-ingestion-ocr` (at `0d576ab`, uncommitted & unpushed)\
**Subsystem Location:** [backend/src/eureka/newspaper/](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper)\
**Migration Head:** `007_newspaper_foundation` *(unchanged — zero `008_*` migration required)*\
**Phase Status:** **COMPLETE** *(All four verification levels — Level 1 unit/mock/isolation, Level 2 PostgreSQL 16 `5433` concurrent `SKIP LOCKED` / crash-window / lease CAS / Celery entrypoint checks, Level 3 full 29-file backend regression suite [`311 passed, 1 skipped, 0 failed`], and Level 4 5-page E2E simulation — passed cleanly. Production OCR engine integration, Marathi accuracy benchmarking, HTTP routes, and UI/Manual Clipping remain intentionally deferred per scope.)*\
**Date:** 2026-12-14

---

## 1. Architectural Decisions & Schema Reuse

1. **Zero Schema Migration Needed (`007_newspaper_foundation` Preserved):**
   - `newspaper_pages` already provides `status`, `attempt_count`, `claimed_at`, `worker_id`, `claim_token`, `lease_expires_at`, `last_error`, `extraction_method` (`String(32)`), `ocr_engine`, `ocr_model_version`, `confidence`, and `ix_newspaper_pages_status_lease`.
   - `newspaper_job_outbox` already provides `status`, `attempts`, `available_at`, `dispatched_at`, `celery_task_id`, `processed_at`, `last_error`, and `ix_newspaper_job_outbox_dispatch_poll`.
   - Extending `NewspaperExtractionMethod` in [enums.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/enums.py) with `MOCK = "MOCK"` alongside `PDF_TEXT` and `OCR` required zero schema DDL changes.
2. **Isolation from Existing Pipelines & Queues:**
   - Added queue `newspaper_ocr` and task route `eureka.newspaper.tasks.* -> newspaper_ocr` cleanly in [celery_app.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/celery_app.py), plus Beat schedules `dispatch-newspaper-outbox-every-5s` and `recover-newspaper-leases-every-30s` inside the single existing Beat configuration.
   - All five general worker queues (`default`, `quad_ingestion`, `irf_binding`, `processor`, `outbox`) and all existing QUAD/IRF/Neo4j `outbox_events` tasks remain untouched.
   - Added isolated `newspaper_worker` service (`-Q newspaper_ocr`, `profiles: [newspaper, full]`) and `eureka_newspaper_assets` volume in [docker-compose.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/docker-compose.yml).
3. **Storage & Non-Fabrication Guard:**
   - Phase 4A verifies `LocalNewspaperStorage` SHA-256 integrity on available assets before invoking `BaseOCREngine`. For PDF-origin editions (`rendered_image_key is None`), Phase 4A verifies `edition.original_asset_key` SHA-256 and leaves `rendered_image_key = None` rather than fabricating fake page PNGs while PDF library licensing (`D10`/`D11`) remains pending.

---

## 2. Files Added & Modified in Phase 4A

### Added Files
- [backend/src/eureka/newspaper/ocr/\_\_init\_\_.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/ocr/__init__.py) — OCR package exports.
- [backend/src/eureka/newspaper/ocr/base.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/ocr/base.py) — `BaseOCREngine`, `PageProcessingRequest`, `OCRPageResult`, `OCRFailureKind`, `OCRProcessingError`, `RetryableOCRError`, `NonRetryableOCRError`, `normalize_ocr_text`, `normalize_ocr_result`.
- [backend/src/eureka/newspaper/ocr/mock.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/ocr/mock.py) — `DeterministicMockOCREngine` (`[MOCK_OCR_NOT_ACTUAL_EXTRACTION]`, `MockPageBehavior`, network-free, credential-free).
- [backend/src/eureka/newspaper/processing.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/processing.py) — `NewspaperOutboxDispatcher`, `NewspaperPageProcessor`, `refresh_edition_status`, `compute_retry_delay_seconds`, `recover_expired_leases_and_dispatches`, `rerun_failed_page`.
- [backend/src/eureka/newspaper/tasks.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/tasks.py) — `dispatch_newspaper_outbox_task`, `process_newspaper_page_task`, `recover_newspaper_leases_task` (strictly routed to `newspaper_ocr`).
- [backend/tests/test_newspaper_phase4a.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/tests/test_newspaper_phase4a.py) — Four-level Phase 4A test suite (`6 tests`).

### Modified Files
- [backend/src/eureka/newspaper/enums.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/enums.py) — Added `NewspaperExtractionMethod.MOCK`.
- [backend/src/eureka/newspaper/\_\_init\_\_.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/newspaper/__init__.py) — Exported OCR and processing domain classes cleanly without importing `celery_app`.
- [backend/src/eureka/core/config.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/config.py) — Added `NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS`, `NEWSPAPER_OUTBOX_BATCH_SIZE`, `NEWSPAPER_OCR_RETRY_BASE_SECONDS`, `NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS`, `NEWSPAPER_OCR_ENGINE="mock"`, and validation checks inside `newspaper_is_configured_safely`.
- [backend/src/eureka/core/celery_app.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/celery_app.py) — Added `eureka.newspaper.tasks`, `newspaper_ocr` queue/route, and Beat schedules.
- [backend/docker-compose.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/docker-compose.yml) — Added `newspaper_worker` service and `eureka_newspaper_assets` volume.
- [backend/tests/test_newspaper_phase2.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/tests/test_newspaper_phase2.py) — Updated lines `579–584` to verify permanent general-queue isolation (`default, quad_ingestion, irf_binding, processor, outbox` untouched and non-newspaper routes excluded from `newspaper_ocr`) now that Phase 4A registers `eureka.newspaper.tasks`.
- [docs/features/newspaper/decision.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/decision.md) & [docs/features/newspaper/flow.md](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/docs/features/newspaper/flow.md) — Recorded Phase 4A architecture, state flows, retry/recovery policy (`D12`), and locked V1 Manual Clipping requirements (`D13`).

---

## 3. State Transitions, Retry Policy & Recovery Flow

### Page Lifecycle (`NewspaperPageStatus`)
- `PENDING` / `RETRY_ELIGIBLE` -> (`NewspaperOutboxDispatcher`) -> `QUEUED`
- `PENDING` / `QUEUED` / `RETRY_ELIGIBLE` -> (`claim_page` via `FOR UPDATE SKIP LOCKED`) -> `PROCESSING` (`attempt_count++`, fresh `claim_token`, `lease_expires_at = now + lease_ttl`)
- `PROCESSING` -> (`persist_success` CAS on `id, claim_token, status='PROCESSING', lease_expires_at >= now`) -> `COMPLETED`
- `PROCESSING` -> (`persist_failure` CAS with `RetryableOCRError` & `attempt_count < NEWSPAPER_OCR_MAX_ATTEMPTS`) -> `RETRY_ELIGIBLE` + new delayed `PAGE_OCR_RETRY` row in `newspaper_job_outbox` (`delay = min(base * 2^(attempt-1), 900s)`, or `retry_after_seconds` override)
- `PROCESSING` -> (`persist_failure` CAS with `NonRetryableOCRError` OR `attempt_count >= NEWSPAPER_OCR_MAX_ATTEMPTS`) -> terminal `FAILED`
- `PROCESSING` -> (`recover_expired_leases_and_dispatches` when `lease_expires_at < now`) -> `RETRY_ELIGIBLE` + `PAGE_OCR_LEASE_RECOVERY` outbox job (or `FAILED` if attempts exhausted). Active/renewed leases (`lease_expires_at >= now`) are never disturbed regardless of job age.
- `FAILED` -> (`rerun_failed_page` without reacquiring edition) -> `RETRY_ELIGIBLE` (`attempt_count=0` by default) + `PAGE_OCR_MANUAL_RERUN` outbox job.

### Edition Aggregate Status (`refresh_edition_status`)
- All pages `COMPLETED` -> `COMPLETED`; all pages `FAILED` -> `FAILED`; mix of terminal `COMPLETED` + `FAILED` -> `PARTIAL_FAILURE`; work still active/queued alongside finished/failed pages -> `PROCESSING`; all `QUEUED` -> `QUEUED`.

### Outbox Crash-Window & Recovery (`NewspaperJobOutbox.status`)
- `PENDING` (`available_at <= now`) -> `FOR UPDATE SKIP LOCKED` -> pre-allocated `celery_task_id` -> publish -> `DISPATCHED` (`dispatched_at`, `attempts++`).
- Publish exception before commit -> `attempts++`, exponential backoff `available_at`, keeps `PENDING` until `NEWSPAPER_OCR_MAX_ATTEMPTS`, then `FAILED`.
- Publish succeeded + crash before commit -> outbox stays `PENDING`; delayed duplicate delivery hits `claim_page()` idempotent skip (`already_completed` / `active_lease`) and reconciles outbox job to `PROCESSED`.
- Committed `DISPATCHED` + worker never claimed past `NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS` -> recovered back to `PENDING` (or reconciled `PROCESSED`/`FAILED` if page already finished).

---

## 4. Services Actually Started vs Simulated

| Component | Real vs Simulated in Phase 4A Verification | Exact Details |
|---|---|---|
| **PostgreSQL 16 (`5433`)** | **Actually Started & Verified** | Disposable `postgres:16-alpine` container (`eureka_postgres`, DB `eureka_migration_disposable` on port `5433`), migrated via `alembic upgrade head` (`007_newspaper_foundation`) and exercised with concurrent multi-session `FOR UPDATE SKIP LOCKED` locks and CAS updates, then torn down cleanly (`docker compose down -v`). Port `5432` never touched. |
| **Private Asset Storage** | **Actually Executed** | `LocalNewspaperStorage` writing/verifying SHA-256 PDF fixtures on disk under pytest `tmp_path`. |
| **Compose Topology** | **Syntax/Config Verified** | `docker compose -f backend/docker-compose.yml config --quiet` exited `0` validating `newspaper_worker` alongside `celery_worker` and `celery_beat`. Container image build remains subject to existing Phase 0 `P0-L2-02` TLS exception. |
| **Celery Broker / Beat / Worker Daemons** | **Simulated In-Process** | Celery routing, queues, Beat schedules, and `@celery_app.task` entrypoints (`.run(...)` with PG16 `Session`) were executed directly in-process; live Redis/Celery worker/Beat daemon processes were not started in Phase 4A. Broker disconnects, stale worker slowdowns, duplicate deliveries, and lease expiries were deterministically simulated via injected callbacks and explicit timestamps. |
| **OCR Engine** | **Deterministic Mock Only** | `DeterministicMockOCREngine` (`mock-phase4a-v1`) executed with explicit `[MOCK_OCR_NOT_ACTUAL_EXTRACTION]` output; zero real OCR ML libraries loaded. |

---

## 5. Four-Level Verification Results

All tests ran after the final edit with `NO_PROXY=127.0.0.1,localhost` (isolating host `HTTP_PROXY=127.0.0.1:57600` from loopback Hermes probes) against live disposable PostgreSQL 16 on port `5433`:

| Level | Command | Result | Verified Scope |
|---|---|---|---|
| **Level 1 & Level 2 & Level 4 (Phase 4A)** | `.\.venv\Scripts\python.exe -m pytest tests\test_newspaper_phase4a.py -v --tb=short` | **`6 passed, 0 failed`** (`12.19s`) | `test_l1_mock_ocr_engine_success_failures_and_nfc_normalization`, `test_l1_backoff_feature_flag_and_celery_queue_isolation`, `test_l1_docker_compose_validates_cleanly_with_isolated_newspaper_worker`, `test_l2_concurrent_skip_locked_outbox_and_page_claim`, `test_l2_crash_window_recovery_lease_renewal_and_zero_fabricated_assets`, and `test_l4_full_five_page_e2e_simulation_retries_leases_partial_failure_and_rerun`. |
| **Level 3 (Full Backend Regression)** | `.\.venv\Scripts\python.exe -m pytest tests\ -q --tb=short` | **`311 passed, 1 skipped, 0 failed`** (`210.99s`) | All 29 backend test files including Phase 2 (`9 passed`), Phase 3 (`8 passed`), Phase 4A (`6 passed`), Alembic migrations (`38 passed`), QUAD, IRF, Neo4j outbox, models, API endpoints, Copilot, Hermes fallback (`1` opt-in live test skipped cleanly). |

---

## 6. Known Limitations & Items Intentionally Deferred

1. **Simulated Broker Delivery:** Real Redis broker + separate `celery -Q newspaper_ocr` + `celery beat` live daemon smoke tests wait for containerized/brokered integration alongside Phase 4B once engine licensing settles.
2. **Real OCR & Marathi Accuracy (`BLOCKED`):** OCR engine selection remains blocked pending Phase 1 Marathi broadsheet samples and human reference verification.
3. **PDF Rendering Licensing (`BLOCKED`):** Production PDF page rendering (`pypdfium2` permissive candidate vs commercial PyMuPDF) still awaits legal approval.
4. **Deferred to Later Phases (Strict Exclusions Honored):** Public/authenticated `/api/v1/newspaper/*` FastAPI routes, MCC viewer integration + locked V1 Manual **Clip** toolbar/crop flow (`D13`), pull-only SFTP/publisher adapters, and optional Gemini features.
