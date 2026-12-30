# Project EUREKA — Phase 4E: Authenticated Newspaper API Integration & Backend Acceptance

**Status:** `COMPLETE WITHIN APPROVED SCOPE`\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Feature Flag Default:** `NEWSPAPER_PIPELINE_ENABLED=false` (routes are **not** mounted when disabled)\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-20\

---

## 1. Registered FastAPI Endpoints (`/api/v1/newspaper`, Tag: `Newspaper`)

Mounted conditionally in `backend/src/eureka/api/main.py` **only** when `settings.NEWSPAPER_PIPELINE_ENABLED` is `true`. All 11 handlers are regular `def` functions (threadpool-safe for synchronous SQLAlchemy `sync_db_context` sessions and private filesystem reads) protected by existing `get_current_user` JWT verification read-only.

| # | Method | Actual Path | `operation_id` | Permission | Service Method | Success | Error Codes |
|---:|---|---|---|---|---|---|---|
| 1 | `GET` | `/api/v1/newspaper/publications` | `newspaper_list_publications` | `LIST_PUBLICATIONS` | `list_publications` | `200` | `401`, `403`, `500`, `503` |
| 2 | `GET` | `/api/v1/newspaper/editions` | `newspaper_list_editions` | `LIST_EDITIONS` (district-scoped) | `list_editions` | `200` | `400`, `401`, `403`, `500`, `503` |
| 3 | `POST` | `/api/v1/newspaper/editions/upload` | `newspaper_upload_edition` | `UPLOAD_EDITION` (admin only; checked before reading bytes) | `upload_edition` (`strict_publication_code=True`) | `202` created / `200` dup | `400`, `401`, `403`, `409`, `413`, `422`, `500`, `503` |
| 4 | `GET` | `/api/v1/newspaper/editions/{edition_id}` | `newspaper_get_edition_detail` | `VIEW_PAGE` (district-scoped) | `get_edition_detail` | `200` | `401`, `403`, `404`, `422`, `500`, `503` |
| 5 | `GET` | `/api/v1/newspaper/editions/{edition_id}/status` | `newspaper_get_processing_status` | `VIEW_PROCESSING_STATUS` (district-scoped) | `get_processing_status` | `200` | `401`, `403`, `404`, `500`, `503` |
| 6 | `GET` | `/api/v1/newspaper/editions/{edition_id}/pages` | `newspaper_list_edition_pages` | `VIEW_PAGE` (district-scoped) | `list_edition_pages` | `200` | `401`, `403`, `404`, `500`, `503` |
| 7 | `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}` | `newspaper_get_page_metadata` | `VIEW_PAGE` + cross-edition match | `get_page_metadata` | `200` | `401`, `403`, `404`, `500`, `503` |
| 8 | `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/image` | `newspaper_get_page_image` | `ACCESS_PAGE_IMAGE` + cross-edition match | `get_page_image` | `200` binary (`private, no-store`) | `401`, `403`, `404`, `500`, `503` |
| 9 | `GET` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/text` | `newspaper_get_page_text` | `READ_OCR_TEXT` + cross-edition match (`include_mock=False` fixed) | `get_page_text` | `200` | `401`, `403`, `404`, `500`, `503` |
| 10 | `GET` | `/api/v1/newspaper/search` | `newspaper_search_content` | `SEARCH_CONTENT` (SQL `allowed_edition_ids`, `include_mock=False` fixed) | `search_content` | `200` | `400`, `401`, `403`, `422`, `500`, `503` |
| 11 | `POST` | `/api/v1/newspaper/editions/{edition_id}/pages/{page_id}/retry` | `newspaper_retry_failed_page` | `RETRY_FAILED_PAGE` (admin only) | `retry_failed_page` | `202` | `401`, `403`, `404`, `409`, `500`, `503` |

- Static `/editions/upload` is registered strictly **before** dynamic `/editions/{edition_id}`.
- `include_mock` and internal worker diagnostics are **never** exposed over ordinary user-facing HTTP endpoints.
- Protected image headers: `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`, `ETag: "<sha256>"`, `Content-Length`, `X-Physical-Page-Number`, and optional `X-Image-Width-Px` / `X-Image-Height-Px`. Zero storage keys, local paths, or query-param tokens.

---

## 2. Publication Identity & District Metadata Policy

- **Canonical publication codes (`contracts.py`, matching MCC `NewspaperScreen.tsx`):**
  - `lokmat` ← `lokmat`, `lokmat_marathi`, `lokmat-marathi`
  - `maharashtratimes` ← `maharashtratimes`, `maharashtra_times`, `maharashtra-times`
  - `loksatta` ← `loksatta`
  - `sakal` ← `sakal`
  - `lokmat_samachar` ← `lokmat_samachar`, `lokmat-samachar` *(Hindi sister edition — strictly separate from Marathi `lokmat`)*
- `POST /editions/upload` enforces `strict_publication_code=True` (unknown identifiers rejected with `400 VALIDATION_ERROR`). Existing pre-alias DB rows are never mutated or merged automatically; read-only fallback in `get_publication_by_code()` keeps legacy lookups safe.
- **Trusted district metadata:** Upload API accepts **no** arbitrary metadata JSON from clients. `upload_edition()` derives `metadata.district_code` strictly server-side from `resolve_canonical_district_code(edition_code)` against EUREKA's authoritative 36-district registry (`eureka.core.reference_data.DISTRICTS`).

---

## 3. Search Behavior & Safeguards

- **Default:** `fuzzy=false` on `GET /search` and `NewspaperSearchRequestDTO` (SQL event instrumentation verified zero `%>` and zero `word_similarity` in executed SQL even on zero-hit queries).
- **Date windows (`Asia/Kolkata` IST):**
  - Archive search (no `edition_id`, no `publish_date`, no `date_from`/`date_to`): defaults to **7 inclusive IST calendar days** (`NEWSPAPER_SEARCH_DEFAULT_ARCHIVE_DAYS=7`).
  - Maximum single-request archive span: **30 inclusive IST calendar days** (`NEWSPAPER_SEARCH_MAX_ARCHIVE_DAYS=30`; >30d returns `400 VALIDATION_ERROR`).
  - Explicit `edition_id` or `publish_date` bypasses the archive default so historical editions remain retrievable.
- **Timeout handling:** Transaction-local PostgreSQL `statement_timeout` (`NEWSPAPER_SEARCH_TIMEOUT_MS=5000`); `QueryCanceled` (`57014`) rolls back cleanly so the session remains reusable and returns `503 SEARCH_TIMEOUT`.

---

## 4. Sanitized Tested HTTP Examples (Captured from Live Uvicorn Smoke)

- **Upload (`POST /api/v1/newspaper/editions/upload`, alias `lokmat_marathi` → `202`):**
  ```json
  {
    "edition_id": "eb29e9b4-0f06-43f7-a980-ad70ff8fa82b",
    "publication_code": "lokmat",
    "edition_code": "mumbai-city",
    "publish_date": "2026-12-20",
    "status": "QUEUED",
    "original_sha256": "<64-hex-sha256>",
    "page_count": 12,
    "jobs_enqueued": 12,
    "created": true,
    "deduplicated": false
  }
  ```
- **Image headers (`GET .../pages/{page_id}/image` → `200 image/png`):**
  `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`, `ETag: "<sha256>"`, `Content-Length: 90`, `X-Image-Width-Px: 32`, `X-Image-Height-Px: 20`, `X-Physical-Page-Number: 10`.
- **Page text (`GET .../pages/{page_id}/text` → `200`, synthetic `PDF_TEXT` fixture):**
  ```json
  {
    "publication_code": "lokmat",
    "edition_code": "mumbai-city",
    "publish_date": "2026-12-20",
    "physical_page_number": 10,
    "printed_page_number": null,
    "status": "COMPLETED",
    "image_available": true,
    "ocr_text_available": true,
    "extraction_method": "PDF_TEXT",
    "ocr_engine": "pypdfium2",
    "is_mock": false,
    "accuracy_verified": false,
    "error_summary": null
  }
  ```
- **Exact search (`GET /api/v1/newspaper/search?q=<token>` → `200`):**
  `count: 1`, `has_more: false`, `fuzzy_applied: false`, `effective_date_from: "2026-12-14"`, `effective_date_to: "2026-12-20"`, `hits[0].match_mode: "exact"`, `hits[0].similarity_score: 1.0`, `hits[0].physical_page_number: 10`.

---

## 5. Frontend Integration Handoff (Phase 5 Reference)

- **Recommended fetch order (avoid eager full-issue downloads):**
  1. `GET /api/v1/newspaper/publications`
  2. `GET /api/v1/newspaper/editions?publication_code=...&date_from=...&date_to=...`
  3. `GET /api/v1/newspaper/editions/{edition_id}` (or `/pages` for numeric `1..N` tabs)
  4. `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/image` (only for selected page, via authenticated Next.js proxy forwarding `Authorization: Bearer ...` — never query-param tokens!)
  5. `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/text`
  6. `GET /api/v1/newspaper/search?q=...` (default `fuzzy=false`, pass `edition_id` or date range for historical search; navigate via `hits[i].edition_id` + `hits[i].page_id`)
- **Manual clipping readiness:** Use `X-Image-Width-Px` / `X-Image-Height-Px` + `ETag` (SHA-256) to map display coordinates cleanly to original-resolution pixels client-side in Phase 5.
- **Image validation boundary:** Core API runs pure-Python PNG (`IHDR` CRC-32, dimensions, `IEND`), JPEG (`SOI`/`EOI`, `SOF0..SOF3` dimensions), and TIFF (`II*`/`MM*`, IFD offset bounds). Full pixel-stream decoding runs in the isolated worker (`Pillow`) before marking a page `COMPLETED`.
- **Remaining `NewspaperScreen.tsx` mismatches:** Replace static mocks with API fetches, add `<input type="date">`, implement Next.js authenticated proxy routes for binary images, handle loading/empty/`401`/`403`/`404`/`409`/`503` banners, and render canonical text with `accuracy_verified: false` notice.

---

## 6. Verification Evidence & Reproduction (PowerShell)

| Run | Environment | Collected | Passed | Failed | Skipped | Deselected | Time / Exit |
|---|---|---:|---:|---:|---:|---:|---|
| **Live local Uvicorn TCP smoke (`live_uvicorn_smoke_4e.py`)** | `uvicorn eureka.api.main:app` (`127.0.0.1:53157`, `PG16:5433`, `Redis:6389`) | — | **PASS** (11/11 OpenAPI paths, JWT, `202`, `image` SHA-256, `403`, search) | `0` | `0` | `0` | `UVICORN_RC=0` |
| **Final consolidated 22-file L4 (`task-947`)** | `backend/.venv`, `ENVIRONMENT=test`, `PG16:5433`, `Redis:6389`, `DATABASE_URL` + `EUREKA_TEST_DB_URL` + `EUREKA_TEST_REDIS_URL` | `236` | **`233`** | **`0`** | `3` | `0` | `395.99s` / **`RC=0`** |
| **Supplementary isolated worker venv (`task-947`)** | `eureka-newspaper-worker-test-venv` (`paramiko` + `pypdfium2` + `Pillow`), `PG16:5433` | `33` | **`33`** | **`0`** | `0` | `0` | `56.42s` / **`RC=0`** |

- Exact 3 skips in `backend/.venv` (all subsequently **passed** inside the supplementary worker venv above): (1) `paramiko` absent, (2) `pypdfium2` absent, (3) `pypdfium2/Pillow` absent.
- Earlier runs before `DATABASE_URL` / `_IncludedRouter` fix: `task-919` (`3 passed, 1 failed`), `task-928` (`232 passed, 1 failed, 3 skipped` — `test_api_endpoints.py` defaulted `DATABASE_URL` to `5432`).

**PowerShell reproduction:**
```powershell
docker run -d --name eureka_p4e_pg16 -e POSTGRES_USER=eureka_user -e POSTGRES_PASSWORD=eureka_p4e_pass -e POSTGRES_DB=eureka_migration_disposable -p 127.0.0.1:5433:5432 postgres:16-alpine
docker run -d --name eureka_p4e_redis -p 127.0.0.1:6389:6379 redis:7-alpine redis-server --appendonly no
$env:ENVIRONMENT="test"; $env:DATABASE_URL="postgresql://eureka_user:eureka_p4e_pass@127.0.0.1:5433/eureka_migration_disposable"
$env:POSTGRES_HOST="127.0.0.1"; $env:POSTGRES_PORT="5433"; $env:POSTGRES_DB="eureka_migration_disposable"; $env:POSTGRES_USER="eureka_user"; $env:POSTGRES_PASSWORD="eureka_p4e_pass"
$env:EUREKA_TEST_DB_URL="postgresql+psycopg2://eureka_user:eureka_p4e_pass@127.0.0.1:5433/eureka_migration_disposable"
$env:EUREKA_TEST_REDIS_URL="redis://127.0.0.1:6389/0"; $env:REDIS_HOST="127.0.0.1"; $env:REDIS_PORT="6389"; $env:NO_PROXY="127.0.0.1,localhost"
Push-Location backend; .\.venv\Scripts\alembic.exe upgrade head; .\.venv\Scripts\python.exe -m pytest tests\test_newspaper_phase4e_api.py -v; Pop-Location
docker rm -fv eureka_p4e_pg16 eureka_p4e_redis
```

---

## 7. Known Limitations & External Dependencies

- **External team responsibility:** Shared JWT/CORS/WebAuthn security remediation (`S1`–`S10`; Phase 4E tests use `create_access_token` only in isolated tests, not `DevTokenRequest` as proof of production auth security).
- **Pending approvals:** DGIPR decision on Collector/DIO upload/retry/statewide permissions; operator retention & evidence-JSON pruning policy.
- **Production deployment dependencies:** Linux CUDA build of `Dockerfile.newspaper-gpu-worker`, full Celery+Redis+PG16+GPU run, authorized publisher/DGIPR SFTP feed & OpenSSH `sshd` test, orchestration guaranteeing single active worker mode per queue, `P0-L2-02` `ghcr.io` exception on `backend/Dockerfile`.
- **Deferred:** `24/24 VERIFIED` Marathi GT / CER / WER, formal production OCR engine selection, Document AI (GCP access), *Sakal* real OCR validation, live Celery OS `SIGKILL` worker test, Phase 5 MCC frontend + authenticated proxy + manual clipping UI.
