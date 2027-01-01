# Project EUREKA — Phase 4D.3: Newspaper Backend Hardening, Operational Reliability & API Readiness

**Status:** `COMPLETE WITHIN APPROVED SCOPE`\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Date:** 2026-12-20\

---

## 1. Implemented Scope

All changes remain strictly inside Newspaper feature boundaries (no shared auth/CORS edits, no migrations beyond `007_newspaper_foundation`, no HTTP routes registered in `eureka.api.main`, no frontend edits, no lockfile changes, no Kaggle/GCP/external calls):

- **Newspaper authorization policy** (`backend/src/eureka/newspaper/authorization.py`): Fail-closed RBAC & district scoping reusing existing `UserRole` and `TokenData` principal shape read-only.
- **Unregistered API contracts & authorized service layer** (`backend/src/eureka/newspaper/api_contracts.py`, `backend/src/eureka/newspaper/api_service.py`): Pydantic v2 request/response DTOs and `NewspaperReadService` covering all 11 future operations without exposing internal keys, paths, worker IDs, claim tokens, or evidence JSON.
- **Worker production-mock guard** (`backend/src/eureka/newspaper/tasks.py`, `backend/Dockerfile.newspaper-worker`, `backend/docker-compose.yml`): `validate_worker_startup_configuration()` and Docker `ENTRYPOINT` reject active `mock` OCR whenever `ENVIRONMENT=production` and `NEWSPAPER_PIPELINE_ENABLED=true`.
- **Storage & package safeguards** (`backend/src/eureka/newspaper/storage.py`, `backend/src/eureka/newspaper/validators.py`): Symlink-component rejection inside storage root, sanitized `StorageSpaceExhaustedError` (`ENOSPC`) / `OSError` mapping, read-only `inspect_storage_usage()`, `estimate_storage_capacity()`, and ZIP image magic-header validation (PNG/JPEG/TIFF).
- **Search optimization** (`backend/src/eureka/newspaper/repositories.py`): Exact-first two-stage execution in `search_newspaper_pages()` preserving exact ranking/pagination semantics and `build_newspaper_search_statement()` for `EXPLAIN` inspection.
- **Focused verification suite** (`backend/tests/test_newspaper_phase4d3_hardening.py`): 16 tests covering authorization, worker matrix, API contracts, storage faults, PG16 crash-after-render recovery, and live isolated Redis (`6389`) non-eager round-trip.

---

## 2. Newspaper Authorization Matrix (Feature Policy Only)

| Operation | `DG State Admin` | `District Collector` | `DIO Desk` | Missing / Unknown Role |
|---|---|---|---|---|
| `LIST_PUBLICATIONS` | ALLOW | ALLOW | ALLOW | DENY (401/403) |
| `LIST_EDITIONS` | ALLOW (all districts) | ALLOW (district-scoped) | ALLOW (district-scoped) | DENY |
| `VIEW_PAGE` | ALLOW | ALLOW (district-scoped) | ALLOW (district-scoped) | DENY |
| `READ_OCR_TEXT` | ALLOW | ALLOW (district-scoped) | ALLOW (district-scoped) | DENY |
| `SEARCH_CONTENT` | ALLOW | ALLOW (district-scoped, no `include_mock`) | ALLOW (district-scoped, no `include_mock`) | DENY |
| `ACCESS_PAGE_IMAGE` | ALLOW | ALLOW (district-scoped) | ALLOW (district-scoped) | DENY |
| `VIEW_PROCESSING_STATUS` | ALLOW | ALLOW (district-scoped) | ALLOW (district-scoped) | DENY |
| `UPLOAD_EDITION` | ALLOW | DENY *(pending DGIPR approval)* | DENY *(pending DGIPR approval)* | DENY |
| `RETRY_FAILED_PAGE` | ALLOW | DENY *(pending DGIPR approval)* | DENY *(pending DGIPR approval)* | DENY |
| `ADMIN_INGESTION` / `include_mock=true` / internal diagnostics | ALLOW | DENY | DENY | DENY |

- District roles require a non-empty `district_code` claim; editions are matched conservatively against `metadata_json.district_code`, `metadata_json.district_codes`, or normalized `edition_code` prefix (otherwise denied).
- Cross-edition `page_id` mismatch raises `NewspaperAuthorizationError` (`403`).
- **External auth dependency:** Policy tests use synthetic `TokenData` fixtures only and do **not** establish the security of shared JWT/CORS/WebAuthn auth (owned by the platform security team).

---

## 3. Proposed API Contracts (`PROPOSED / UNREGISTERED`)

None of the routes below are registered in `eureka.api.main` during Phase 4D.3.

| Method | Proposed Path | Permission | Service Method | Request / Query | Response DTO | Key Errors |
|---|---|---|---|---|---|---|
| `GET` | `/api/v1/newspaper/publications` | `LIST_PUBLICATIONS` | `list_publications` | — | `list[NewspaperPublicationDTO]` | 401, 403, 503 |
| `GET` | `/api/v1/newspaper/editions` | `LIST_EDITIONS` | `list_editions` | `publication_code`, `edition_code`, `date_from`, `date_to`, `limit<=100`, `offset` | `list[NewspaperEditionSummaryDTO]` | 400, 401, 403, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}` | `VIEW_PAGE` | `get_edition_detail` | `edition_id` | `NewspaperEditionDetailDTO` | 401, 403, 404, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}/pages` | `VIEW_PAGE` | `list_edition_pages` | `limit<=100`, `offset` | `list[NewspaperPageMetadataDTO]` | 401, 403, 404, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}` | `VIEW_PAGE` | `get_page_metadata` | `edition_id`, `page_id` | `NewspaperPageMetadataDTO` | 401, 403, 404, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/image` | `ACCESS_PAGE_IMAGE` | `get_page_image` | `edition_id`, `page_id` | Binary (`NewspaperPageImagePayloadDTO`) | 401, 403, 404, 500, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/text` | `READ_OCR_TEXT` | `get_page_text` | `include_mock` (admin only) | `NewspaperPageTextDTO` | 401, 403, 404, 503 |
| `POST` | `/api/v1/newspaper/search` | `SEARCH_CONTENT` | `search_content` | `NewspaperSearchRequestDTO` | `NewspaperSearchResponseDTO` | 400, 401, 403, 503 |
| `POST` | `/api/v1/newspaper/editions/upload` | `UPLOAD_EDITION` | `upload_edition` | `NewspaperUploadRequestDTO` | `NewspaperUploadAcceptedDTO` | 400, 401, 403, 409, 500, 503 |
| `GET` | `/api/v1/newspaper/editions/{edition_id}/status` | `VIEW_PROCESSING_STATUS` | `get_processing_status` | `edition_id` | `NewspaperProcessingStatusDTO` | 401, 403, 404, 503 |
| `POST` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/retry` | `RETRY_FAILED_PAGE` | `retry_failed_page` | `edition_id`, `page_id` | `NewspaperPageRetryResponseDTO` | 401, 403, 404, 409, 503 |

- Pagination fields strictly distinguish `physical_page_number` (PDF order) from optional `printed_page_number`, `supplement_label`, and `is_double_page_spread` (sourced only from explicit `metadata_json`, never fabricated).
- `engine_confidence_score` is explicitly marked non-accuracy (`accuracy_verified: false` always).
- No migration added for optional pagination metadata; dedicated columns remain deferred.

---

## 4. Worker Compatibility Matrix

| `PIPELINE_ENABLED` | `ENVIRONMENT` | `WORKER_ROLE` | `OCR_ENGINE` | `EXTERNAL_ENABLED` | Outcome |
|---|---|---|---|---|---|
| `false` | `production` | `non_gpu` | `mock` | `false` | **ALLOWED** (dormant safe startup) |
| `true` | `development` | `non_gpu` | `mock` | `false` | **ALLOWED** (`mock`) |
| `true` | `production` | `non_gpu` | `mock` | `false` | **DENY** (`WORKER_MOCK_FORBIDDEN_IN_PRODUCTION`) |
| `true` | `production` | `gpu` | `paddleocr_gpu` | `false` | **ALLOWED** (`paddleocr_gpu`) |
| `true` | `production` | `non_gpu` | `paddleocr_gpu` | `false` | **DENY** (`WORKER_ROLE_ENGINE_MISMATCH`) |
| `true` | `development` | `gpu` | `mock` | `false` | **DENY** (`WORKER_ROLE_ENGINE_MISMATCH`) |
| `true` | `production` | `gpu` | `document_ai` | `true` | **DENY** (`WORKER_ROLE_ENGINE_MISMATCH`) |
| `true` | `production` | `non_gpu` | `document_ai` | `false` | **DENY** (`EXTERNAL_OCR_DISABLED`) |
| `true` | `production` | `non_gpu` | `document_ai` | `true` | **ALLOWED** (`document_ai`) |
| `true` | `production` | `non_gpu` | `unknown_xyz` | `false` | **DENY** (`UNSUPPORTED_OCR_ENGINE`) |
| `true` | `development` | `hybrid` | `mock` | `false` | **DENY** (`WORKER_ROLE_INVALID`) |

- **Compose limitation disclosed:** Compose profiles alone cannot prevent an operator from launching `--profile newspaper` and `--profile newspaper-gpu` simultaneously. Production deployment orchestration must run exactly one active worker mode per queue.

---

## 5. Operational Limits & Storage Capacity Projections

- **Existing validated limits:** `100 MiB` PDF/ZIP upload, `128` pages/edition, `256` ZIP entries, `256 MiB` cumulative uncompressed ZIP bytes, `25x` compression ratio, PNG/JPEG/TIFF magic headers enforced, `12,000 px` max render side / `100,000,000` max pixels, `300s` default lease, bounded retries, private root containment with symlink rejection and sanitized `ENOSPC`/`OSError` errors.
- **Projected storage (`56 pages/day`, scaled from Phase 4D.2 measured 12-page issue: `29.06 MiB` PDF + `121.71 MiB` PNG + `21.78 MiB` evidence JSON + `0.42 MiB` text = `14.41 MiB/page`):**

| Retention | Total Pages | PDF (MiB) | Rendered PNG (MiB) | Evidence JSON (MiB) | Text (MiB) | Total w/ Evidence | Total w/o Evidence |
|---|---:|---:|---:|---:|---:|---:|---:|
| **30 days** | `1,680` | `4,068.4` | `17,039.4` | `3,049.2` | `58.8` | **`23.65 GiB`** | **`20.67 GiB`** |
| **90 days** | `5,040` | `12,205.2` | `51,118.2` | `9,147.6` | `176.4` | **`70.94 GiB`** | **`62.01 GiB`** |
| **365 days** | `20,440` | `49,498.9` | `207,312.7` | `37,098.6` | `715.4` | **`287.72 GiB`** | **`251.49 GiB`** |

*Excludes offsite backups, PostgreSQL tables/GIN indexes, filesystem block slack, retry orphan churn, and high-resolution outlier pages. No automatic deletion or retention policy is active; retention period and evidence pruning require operator approval.*

---

## 6. Marathi Search Performance (Disposable PG16, Port `5433`)

Deterministic varied synthetic Marathi+English corpus (`~4.4 KB` UTF-8/page, `ANALYZE` run per tier, 5 timed iterations after 1 warm-up).

- **Baseline tiers (before exact-first optimization):**
  - `392` rows (`5,336 kB` total, `newspaper_pages` `632 kB`, `trgm` GIN `4,480 kB`): common `56.6–61.3 ms`, exact `108.5–190.4 ms`, typo `371.2–423.8 ms`, mixed `307.0–411.2 ms`, rare/miss `251.3–277.1 ms`, exact-only `28.5 ms`.
  - `1,680` rows (`8,600 kB` total, `newspaper_pages` `2,688 kB`, `trgm` GIN `5,464 kB`): common `188.1–201.6 ms`, typo `997.0–1,057.4 ms`, mixed `1,017.2–1,205.2 ms`, rare `6.0 ms`, escaped `4.7 ms`, exact-only `46.4 ms`.
  - `5,040` rows (`19 MB` total, `newspaper_pages` `8,064 kB`, `trgm` GIN `10 MB`): see Before/After below.

- **5,040-row Before vs After (`search_newspaper_pages()` exact-first two-stage query):**

| Query | Hits | Before med (ms) | After med (ms) | After p95 (ms) | Change |
|---|---:|---:|---:|---:|---:|
| `mixed_dgipr_mumbai` | `20` | `4,323.11` | **`104.26`** | `106.62` | **`41.5x faster`** |
| `exact_prasiddha` | `20` | `1,287.93` | **`126.50`** | `128.70` | **`10.2x faster`** |
| `dev_numeral` (`२०२६`) | `20` | `559.58` | **`209.03`** | `241.23` | **`2.7x faster`** |
| `common_maharashtra` | `20` | `509.21` | **`211.23`** | `221.57` | **`2.4x faster`** |
| `asc_numeral` (`2026`) | `20` | `533.81` | **`228.62`** | `244.04` | **`2.3x faster`** |
| `exact_mahanagarpalika` | `20` | `287.06` | **`123.46`** | `129.33` | **`2.3x faster`** |
| `common_mumbai` | `20` | `463.91` | **`226.87`** | `238.08` | **`2.0x faster`** |
| `mixed_marathi_eng` | `20` | `3,557.58` | `2,762.68` | `2,851.00` | `1.3x` (0 exact → fuzzy CPU) |
| `typo_mahanagarpalaka` | `20` | `2,111.80` | `1,878.50` | `2,712.95` | `1.1x` (0 exact → fuzzy CPU) |
| `typo_prasidva` | `20` | `3,311.48` | `2,954.80` | `4,627.85` | `1.1x` (0 exact → fuzzy CPU) |
| `short_term` (`पु`) | `20` | `663.72` | `678.80` | `910.71` | unchanged |
| `rare_term` | `5` | `7.89` | `12.10` | `18.33` | +4.2 ms (GIN) |
| `no_match` | `0` | `6.64` | `13.84` | `15.73` | +7.2 ms (GIN) |
| `escaped_special` | `20` | `7.56` | `12.69` | `16.84` | +5.1 ms (GIN) |

- **Finding:** `ix_newspaper_pages_ocr_text_trgm` prunes rare/miss queries to `~7–14 ms` at `5,040` rows. Exact-first two-stage execution eliminates unnecessary `word_similarity()` overhead on common/mixed exact queries (`2.0x–41.5x` faster). Broad typo-only queries remain `1.9–3.0s` on laptop PG16 when thousands of rows share Devanagari trigrams above threshold `0.35`. Note these are synthetic laptop measurements, not production SLAs.

---

## 7. Four-Level Test Results (Reported Separately Per Run)

| Run | Command / Environment | Result | Notes |
|---|---|---|---|
| **Consolidated 19-file suite (`task-716`)** | `pytest` on 13 Newspaper + 6 neighboring files (`PG16:5433`, `Redis:6389`, `EUREKA_TEST_DB_URL` set) | `215 passed, 2 failed, 4 skipped` (`256.68s`) | All **18** pre-existing + neighboring files (`215` tests, incl. 38 Alembic PG16 migrations & all Phase 2–4D.2 tests) passed `0` failures. The 2 failures were assertion-name mismatches in the new Phase 4D.3 test file (`PENDING` vs `RETRY_ELIGIBLE`, `reclaimed_pages` vs `expired_leases_requeued`). |
| **Phase 4D.3 suite post-fix** | `pytest tests\test_newspaper_phase4d3_hardening.py -v` (`PG16:5433`, `Redis:6389`) | **`16 passed, 0 failed`** (`3.31s`) | Covers L1 authz matrix, 11-case worker matrix, API contracts/service, storage `ENOSPC`/symlink/magic/capacity, L2 PG16 crash-after-render + stale worker + partial-failure rerun, and L3 isolated Redis `6389` non-eager round-trip. |
| **Dockerfile `ENTRYPOINT` guard check** | Direct Python invocation of `Dockerfile.newspaper-worker` `ENTRYPOINT` expression | **PASS** | `production` + active `mock` → `RC=1`; `production` + dormant `mock` → `RC=0`; `non_gpu` + `paddleocr_gpu` → `RC=1`. |
| **Container cleanup** | `docker rm -fv eureka_p4d3_pg16 eureka_p4d3_redis` | **CLEAN** | Only Phase 4D.3 containers removed; unrelated containers and host PG port `5432` untouched. |

*(First run `task-705` without `EUREKA_TEST_DB_URL` caught a real bug in `api_service.py`: `rerun_failed_page` omitted `settings=self.settings`, fixed before `task-716`.)*

---

## 8. Reproduction Instructions

1. Start disposable `postgres:16-alpine` on `127.0.0.1:5433` (`eureka_migration_disposable`) and `redis:7-alpine` on `127.0.0.1:6389`.
2. Set `POSTGRES_HOST=127.0.0.1`, `POSTGRES_PORT=5433`, `POSTGRES_DB=eureka_migration_disposable`, `EUREKA_TEST_DB_URL`, `REDIS_HOST=127.0.0.1`, `REDIS_PORT=6389`, and `NO_PROXY=127.0.0.1,localhost`.
3. Run `alembic upgrade head` in `backend/`.
4. Run `pytest tests/test_newspaper_phase4d3_hardening.py -v` (or include the Phase 2–4D.2 and neighboring files listed above).
5. Remove only the disposable containers created for verification.

---

## 9. Remaining Release Dependencies

- **Feature blockers (for production API exposure):** Shared auth/CORS/RBAC remediation (`S1`–`S10`, external team), DGIPR sign-off on district-role write/retry/statewide permissions, and operator decision on retention/evidence-JSON policy.
- **Production deployment dependencies:** Linux NVIDIA CUDA build & smoke test of `Dockerfile.newspaper-gpu-worker`, full Celery+Redis+PG16+GPU integration run, authorized publisher/DGIPR SFTP feed contract & OpenSSH `sshd` test, and orchestration enforcing single active worker mode per queue.
- **Deferred:** `24/24 VERIFIED` Marathi ground truth / CER / WER, formal production OCR engine selection, Google Document AI evaluation (needs GCP access), *Sakal* external validation, optional DB columns for printed page metadata, Phase 0 `P0-L2-02` `ghcr.io` exception on `backend/Dockerfile`, and Phase 5 FastAPI router registration + MCC frontend integration.
