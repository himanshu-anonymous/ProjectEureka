# Project EUREKA — Phase 0 Repository Audit & Implementation Plan

**Project:** Project EUREKA (Maharashtra DGIPR Maha-Command Center)\
**Feature:** Newspaper Ingestion & OCR\
**Audit Date:** 2026-12-13 (Updated after Phase 0 Completion Directive)\
**Base Commit:** `0d576ab` (`main`)\
**Feature Branch:** `feature/newspaper-ingestion-ocr` (created from `0d576ab`, no commits/pushes made)\
**Phase Status:** **COMPLETE WITH APPROVED EXCEPTION** (`P0-L2-02` Docker API build classified as `APPROVED ENVIRONMENTAL EXCEPTION — NOT APPLICATION BUILD VERIFIED`; all other L1–L4 baseline checks, including Celery `inspect ping`, passed)

---

## 1. Repository Overview & Git Audit

### Verified Git State
- **Base Branch & Commit:** `main` at `0d576ab` (`fix(hermes): align Palghar fallback and RBAC tests to canonical MH-03`).
- **Feature Branch:** `feature/newspaper-ingestion-ocr` created directly from `0d576ab` (uncommitted Phase 0 docs remain untracked under `docs/features/newspaper/` pending commit authorization).
- **Tracked Files:** `1,046` files (`git ls-files`), `git diff` on tracked files is **empty**.
- **Tracked Secrets Check:** No `.env` file exists on disk or in Git index; only `.env.example` and `.env.vps.example` are tracked.

### Critical Structural Discovery: Coexisting Root & Subdirectory Applications
The repository contains **two** distinct app layouts side by side:
1. **Authoritative EUREKA Application (`backend/` + `frontend/MCC/`):**
   - `backend/` houses FastAPI (`eureka.api.main:app`), SQLAlchemy 2.0 models, Alembic `001`–`006`, Celery workers, Triton/ONNX models, and `27` pytest files (`289` collected test items). CI runs via [.github/workflows/eureka-ci.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/.github/workflows/eureka-ci.yml) and [.github/workflows/postgres-ci.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/.github/workflows/postgres-ci.yml).
   - `frontend/MCC/` houses the active Next.js `16.4.6` + React `19.3.1` dashboard (`maha-connect-centre`), tested via [.github/workflows/frontend-ci.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/.github/workflows/frontend-ci.yml).
2. **Legacy / Shadow Root Layout (`./src/`, `./tests/`, `./package.json`, `./Dockerfile`, `./docker-compose.vps.yml`):**
   - Root contains an older Next.js `16.4.1` copy (`src/app/`, `src/components/`, `src/savi/`) and legacy `savi` Python modules (`Dockerfile` runs `savi.api.main:app`), referenced by [.github/workflows/frontend-test.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/.github/workflows/frontend-test.yml).
   - Note: Running `next build --webpack` in `frontend/MCC` emitted a Next.js warning detecting the root `package-lock.json` alongside `frontend/MCC/package-lock.json`.
   - **Governance Rule:** Newspaper work targets `backend/` and `frontend/MCC/` exclusively. Root legacy files are preserved untouched without explicit operator approval.

---

## 2. Dependency Provisioning & Python Runtime Investigation

### Provisioning Results (No Lockfile Regeneration, No Package Upgrades, No OCR Deps Added)
- **MCC Frontend (`frontend/MCC`):**
  - Provisioned strictly from committed [package-lock.json](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/package-lock.json) via `npm ci --no-audit --no-fund` (`469` packages installed cleanly into `frontend/MCC/node_modules`, gitignored).
- **EUREKA Backend (`backend/`):**
  - Inspected [pyproject.toml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/pyproject.toml), [uv.lock](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/uv.lock), [requirements.txt](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/requirements.txt), [requirements-ml.txt](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/requirements-ml.txt), and [eureka-ci.yml](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/.github/workflows/eureka-ci.yml).
  - **Manifest Drift Discovery:** `backend/uv.lock` is stale relative to `backend/pyproject.toml` and `backend/requirements.txt` — specifically, `webauthn>=2.0.0` (in `pyproject.toml` & `requirements.txt`) and `pytest`/`pytest-asyncio` (in `requirements.txt`) are absent from `uv.lock`.
  - Provisioned `backend/.venv` on CPython `3.11.17` via `uv sync --frozen` (76 locked packages from `uv.lock`), then installed only the missing manifest/CI test packages without upgrading locked packages: `webauthn==3.0.1`, `pytest==9.2.0`, `pytest-asyncio==1.5.0` (from `requirements.txt`), plus CPU `torch==2.15.0` and `onnxruntime==1.32.0` (matching `eureka-ci.yml` lines 81–82 so all 27 pytest files execute).
  - Side effect observed: `uv sync --frozen` built `eureka-backend` editable metadata at `backend/src/eureka_backend.egg-info/`, which is currently untracked because `*.egg-info/` is omitted from `backend/.gitignore`.

### Python Runtime Discrepancy Analysis
| Source | Python Version Specified | Manifest Used | Verified Status |
|---|---|---|---|
| Root `.python-version` & `backend/.python-version` | `3.11` | `uv.lock` (`>=3.11`) | Verified (`3.11.17` — full 27-file pytest pass: 288 passed, 1 skipped) |
| CI (`.github/workflows/eureka-ci.yml`, `postgres-ci.yml`) | `3.11` | `requirements.txt` + CPU `torch` + `onnxruntime` | Authoritative CI runtime |
| `backend/Dockerfile` | `3.12-slim` | `requirements.txt` | `uv pip compile backend/requirements.txt --python-version 3.12` resolved all 85 packages cleanly; Docker image build blocked locally by `ghcr.io` x509 TLS proxy error |
| Deployment docs (`DEPLOYMENT_RUNBOOK.md`, `SERVER_DEPLOYMENT_PLAN.md`) | `3.12` | `requirements.txt` | Dependency resolution verified for `3.12` (`3.12.15`) |

- **Conclusion & Proposed Solution:** All `backend/requirements.txt` dependencies resolve cleanly on both Python `3.11` and Python `3.12`. However, maintaining `3.11` in `.python-version`/CI alongside `3.12` in `Dockerfile`/deployment docs risks subtle wheel or runtime divergence once Phase 1 introduces OCR engines (e.g., PaddleOCR / ONNX Runtime wheel availability). **Recommendation (requires review before changing):** Verify Phase 1 OCR candidate wheel support on both `3.11` and `3.12`, then align `backend/Dockerfile` + deployment runbooks with `.python-version` + CI (or vice versa) in a single approved change.

---

## 3. Existing Architecture Map & Integration Points

### Backend (`backend/src/eureka/`)
- **Entry Point & Middleware:** [main.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/main.py) initializes `Neo4jGraphService` in `lifespan`, registers `CORSMiddleware`, exposes `POST /api/v1/auth/token`, and mounts 12 routers (`health`, `quad`, `conclusions`, `scoring`, `graph`, `reports_router`, `jobs_router`, `hermes_router`, `copilot_router`, `foundation_router`, `webauthn_router`, `transcription_router`).
- **Auth & RBAC:** [auth.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/auth.py) enforces HS256 JWT tokens via `HTTPBearer` and `require_roles([UserRole...])` with three roles: `DG State Admin`, `District Collector`, `DIO Desk`.
- **Configuration & Fail-Closed DB:** [config.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/config.py) (`Settings`) blocks SQLite URLs and `ALLOW_SQLITE_FALLBACK=true` in `production`/`prod`/`staging`. [database.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/database.py) provides `get_async_db()`, `async_db_context()`, and `sync_db_context()`.
- **ORM Metadata & Alembic:**
  - Models live in [orm.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/models/orm.py) (`eureka.models.base.Base`, 39 tables) and [db/models.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/db/models.py) (`MediaEvent` on `DbBase`, 1 table). Both are unified in [env.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/alembic/env.py) (`target_metadata = [Base.metadata, DbBase.metadata]` — all 40 tables verified in PostgreSQL 16).
  - Migration chain: `001_initial_schema` -> `002_copilot_audit` -> `003_meeting_changes_foundation` -> `004_text_search_and_extraction` -> `005_harmonize_domain_schema` -> `006_reconcile_ownership` (verified head).
  - **Key Integration Finding:** `004_text_search_and_extraction` already enables `pg_trgm`, and [db_resolution.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/db_resolution.py) uses `INTENTIONAL_RAW_GIN_INDEXES` + `include_object` alongside [migration_ownership.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/migration_ownership.py) (EUREKA-DESIGN-2026-004). Any Newspaper GIN index (`gin_trgm_ops`) in migration `007_*` must register in the ownership ledger and `INTENTIONAL_RAW_GIN_INDEXES`.
- **Celery & Outbox:**
  - [celery_app.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/core/celery_app.py) defines 5 queues (`default`, `quad_ingestion`, `irf_binding`, `processor`, `outbox`) and 2 Beat schedules (`poll-outbox-events-every-5s`, `calculate-100-point-index-every-15m`).
  - Both [outbox_worker.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/conclusion/outbox_worker.py#L50-L52) and [outbox_tasks.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/tasks/outbox_tasks.py#L294-L297) mark unknown `aggregate_type` rows in `outbox_events` as `PROCESSED` without dispatching work. This confirms `newspaper_job_outbox` (Option B) is mandatory.
- **QUAD / IRF (Not Reused):** [base.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/quad_ingestion/base.py) and [quad_tasks.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/tasks/quad_tasks.py) bind string payloads into `RawEvent` -> `normalize_and_bind_task` -> `CanonicalEvent`. Newspaper bundles must not use this pipeline.

### Frontend (`frontend/MCC/`)
- **Route & Component:** [page.tsx](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/app/newspaper/page.tsx) renders `NewspaperScreen` inside `DashboardLayout`.
- **Current Mock Implementation:** [NewspaperScreen.tsx](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/components/portal/NewspaperScreen.tsx) (1,739 lines) hardcodes `NEWSPAPER_PUBLICATIONS` (`loksatta`, `sakal`, `maharashtratimes`, `lokmat`) with synthetic articles and HTML broadsheet simulation. [newspaperClippingsData.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/data/newspaperClippingsData.ts) and [NewspaperDataSection.tsx](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/components/commandCenter/left/NewspaperDataSection.tsx) also hold mock/summary clipping figures, and [route.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/app/api/ocr/stream/route.ts) serves in-memory mock records from `serverData.ts`.
- **Integration Points:** [backendClient.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/lib/backendClient.ts) for API calls; [next.config.mjs](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/next.config.mjs) rewrites `/api/v1/:path*` to `BACKEND_URL` / `FASTAPI_BACKEND_URL`; [jwt.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/lib/jwt.ts) + [copilot proxy](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/app/api/v1/copilot/%5B...path%5D/route.ts) demonstrate server-side officer/token resolution from `maha_auth_token`.

### Infrastructure (`backend/docker-compose.yml` & `backend/Dockerfile`)
- Services: `postgres` (`postgres:16-alpine`), `neo4j` (`5.26-community`), `redis` (`7-alpine` with `--requirepass`), `tritonserver`, `api`, `celery_worker` (`-Q default,quad_ingestion,irf_binding,processor,outbox`), `celery_beat`, `qdrant`.
- `docker compose -f backend/docker-compose.yml config --quiet` passed (`exit 0`).
- **Integration Gaps Found:** `backend/Dockerfile` installs only `backend/requirements.txt` (no PyMuPDF, Tesseract, PaddleOCR, or image libs), and `backend/docker-compose.yml` has no persistent volume for newspaper assets and no dedicated `newspaper_ocr` worker service.

---

## 4. Protected Components List (Must Remain Intact)

- `backend/src/eureka/quad_ingestion/*`, `tasks/quad_tasks.py`, `irf_binding/*`, `tasks/irf_tasks.py` — existing news/API/CSV ingestion & semantic event binding.
- `backend/src/eureka/conclusion/outbox_worker.py`, `tasks/outbox_tasks.py`, `outbox_events` table — Neo4j graph projection pipeline.
- `backend/alembic/versions/001_*` through `006_*` — immutable migration history and ownership ledger records.
- `backend/src/eureka/api/auth.py` — RBAC roles and JWT verification.
- `backend/src/eureka/models/orm.py` (`clippings`, `canonical_events`, `media_events`, etc.) — existing domain tables and copilot data sources.
- `backend/src/eureka/copilot/*`, `hermes/*`, `scoring/*`, `processor/*` — existing AI, scoring, and analytics subsystems.
- `frontend/MCC/src/components/` (all non-Newspaper screens, `DashboardLayout`, `Sidebar`, `MainDashboard`, `ThreeColumnDashboard`, `CopilotDrawer`) and existing mock fallback behavior until Phase 5 acceptance.

---

## 5. Proposed Newspaper File Structure (Minimal Target Layout)

*Not created in Phase 0; will be introduced incrementally across Phases 1–5:*

```text
backend/
  alembic/versions/007_newspaper_ingestion_ocr.py     # Phase 2: 4 tables + pg_trgm GIN index + ownership claims
  Dockerfile.ocr                                       # Phase 4: Isolated OCR worker image (optional/target)
  requirements-ocr.txt                                 # Phase 4: PyMuPDF + selected OCR engine deps
  src/eureka/newspaper/
    __init__.py                                        # Phase 2
    config.py                                          # Phase 2: NewspaperSettings / defaults
    models.py                                          # Phase 2: ORM models (publications, editions, pages, job_outbox)
    schemas.py                                         # Phase 3/5: Pydantic request/response & EditionBundle contracts
    storage.py                                         # Phase 2: StorageBackend + safe local persistent volume impl
    repositories.py                                    # Phase 2/4: ACID edition/page/outbox queries + SKIP LOCKED
    adapters/
      base.py                                          # Phase 3: BaseNewspaperAdapter
      direct_upload.py                                 # Phase 3: PDF/ZIP validation, SHA-256, manifest builder
    ocr/
      base.py                                          # Phase 1: BaseOCREngine & ExtractionResult
      pdf_inspector.py                                 # Phase 1: PyMuPDF text-layer usability heuristics + rendering
      engines.py                                       # Phase 1: Benchmarked engine wrapper(s) + NFC normalizer
    services/
      ingestion.py                                     # Phase 3: Edition registration, idempotency, orphan cleanup
    tasks/
      dispatcher.py                                    # Phase 4: Outbox dispatcher + lease recovery Beat tasks
      ocr_worker.py                                    # Phase 4: newspaper_ocr Celery task (lazy OCR imports)
    api/
      router.py                                        # Phase 5: FastAPI endpoints (/api/v1/newspaper/*)
  tests/newspaper/                                     # Phases 1–6: L1–L4 unit, integration, concurrency, security tests
frontend/MCC/
  src/app/api/v1/newspaper/[...path]/route.ts          # Phase 5: Authenticated Next.js proxy (incl. image stream)
  src/lib/backendClient.ts                             # Phase 5: Additive Newspaper API helpers
  src/components/portal/NewspaperScreen.tsx            # Phase 5: Progressive integration with real API + fallback
```

---

## 6. Security & Government-Data Integrity Audit

### Detailed Findings Register

| # | Endpoint / Component | Actual Behavior & Intended Purpose | Evidence | Severity | Pre-existing? | Recommended Remediation | Affects Newspaper? |
|---|---|---|---|---|---|---|---|
| S1 | `POST /api/v1/auth/token` | Issues signed HS256 JWTs for any supplied `username`, `UserRole`, and `district_code` without password verification, rate limiting, or `ENVIRONMENT` guard. Intended as a dev/testing token helper. | [main.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/main.py#L50-L70) | **Critical** (if deployed in prod); **Low** in local dev | Yes | Gate behind `ENVIRONMENT in ("development", "dev", "test", "local")` or replace with authenticated password/SSO login + rate limit. | **Yes** — any caller could mint `DG State Admin` JWTs accepted by Newspaper routes. |
| S2 | MCC `POST /api/auth/login`, `GET /api/auth/me`, & JWT fallback secrets | `login` verifies `MOCK_USERS` 4-digit PIN (`8842`) with **no brute-force rate limiting/lockout**. `me` upgrades a non-HttpOnly `maha_auth_user` cookie directly to `maha_auth_token` JWT without PIN re-verification. Hardcoded fallback JWT secrets exist in `jwt.ts` & `copilot/[...path]/route.ts`. | [login/route.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/app/api/auth/login/route.ts#L29-L92), [me/route.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/app/api/auth/me/route.ts#L43-L67), [jwt.ts](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/frontend/MCC/src/lib/jwt.ts#L5) | **High** | Yes | Enforce non-default `JWT_SECRET`/`FASTAPI_JWT_SECRET` in production, add login rate limiting/lockout, remove `maha_auth_user`-to-JWT upgrade path, wire real `users` DB. | **Yes** — governs MCC user sessions reaching Newspaper proxies. |
| S3 | WebAuthn `/api/v1/auth/webauthn/*` | `/login-options` & `/verify-login` are legitimately public pre-auth flows. However, `/register-options` (`Depends(lambda: None)`), `/verify-registration`, `GET /credentials`, and `DELETE /credentials/{id}` lack authentication/ownership checks; `/verify-login` infers `UserRole` via substring (`"collector"`/`"dio"`). | [webauthn_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/routers/webauthn_router.py#L177-L470) | **High** | Yes | Require `get_current_user` bound to `current_user.username` on registration, listing, and deletion; resolve `UserRole` from `users` table. | **Indirectly** — `/verify-login` issues JWTs accepted by Newspaper routes. |
| S4 | FastAPI `CORSMiddleware` | Configures `allow_origins=["*"]` with `allow_credentials=True`. | [main.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/main.py#L41-L47) | **Medium** | Yes | Replace `"*"` with explicit configured `ALLOWED_CORS_ORIGINS` allowlist. | **Yes** — Newspaper API shares `app` CORS policy. |
| S5 | `POST /api/v1/jobs/trigger-ingestion` | Unauthenticated `POST` reading `english_extreme_scale.csv` and queuing batch Celery chunks without `require_roles`. | [jobs_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/jobs_router.py#L28-L67) | **High** | Yes | Add `Depends(require_roles([UserRole.DG_STATE_ADMIN]))`. | **No** (negative pattern; Newspaper upload/retry must require RBAC). |
| S6 | `/api/v1/transcription/*` | Unauthenticated `/chunk`, `/history`, `/stream` writes `TranscriptSegment` rows, invokes Gemini audio API, and embeds custom SQLite fallback bypassing `database.py`. | [transcription_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/routers/transcription_router.py#L37-L234) | **Medium** | Yes | Require `get_current_user` / `require_roles` and use `core/database.py`. | **No** (Newspaper must use `get_async_db` + `require_roles`). |
| S7 | `GET /api/v1/sources/{type}/{id}` & `GET /api/v1/ticker` | `/ticker` is an intentionally public synthetic headline ticker; `/sources/{type}/{id}` lacks `get_current_user` and district-scope enforcement unlike `/districts/{code}/*` on the same router. | [foundation_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/routers/foundation_router.py#L430-L558) | **Low** (`/ticker`), **Medium** (`/sources`) | Yes | Keep `/ticker` documented if public; add `get_current_user` + `enforce_district_scope` to `/sources/{type}/{id}`. | **No**. |
| S8 | `GET /api/v1/hermes/dm-queue/{code}`, `POST /translate`, `GET /districts`, `GET /stats`, `GET /health` | `/health`, `/stats`, `/districts` are read-only telemetry/36-district reference routes. `/dm-queue/{district_code}` returns `fact_check_tickets` claims without auth and `/translate` calls Gemini without auth. | [hermes_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/routers/hermes_router.py#L83-L324) | **Medium** (`/dm-queue`, `/translate`), **Info** (`/health`, `/stats`, `/districts`) | Yes | Add `get_current_user` + district scoping to `/dm-queue/{code}` and `/translate`. | **No**. |
| S9 | `GET /api/v1/reports/district-performance` | Public aggregate district leaderboard JSON (`total_releases`, `net_sentiment`, `crisis_resolution_rate`); no PII. Embeds SQLite fallback and returns `str(pg_err)` in 500 response. | [reports_router.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/reports_router.py#L38-L117) | **Low** | Yes | Sanitize 500 error string; align auth policy with `backendClient.ts#L297` if made private. | **No**. |
| S10 | `GET /health` & `GET /api/v1/health` | Public liveness/readiness probe returning subsystem statuses (`online`/`unreachable`/`disabled`) and Copilot model ID; no secrets or PII. | [health.py](file:///c:/Users/ACER%20ASPIRE%205/OneDrive/Desktop/ProjectEureka/backend/src/eureka/api/routers/health.py#L10-L30) | **Info** (intended public) | Yes | None required; keep health probe free of secrets. | **Yes** (Newspaper health status will follow same non-sensitive pattern). |

### Mandatory Newspaper-Specific Controls (Phases 2–6)
- **Malformed PDFs:** Validate magic bytes, file size cap, page count cap, and PyMuPDF parsing errors cleanly.
- **ZIP Path Traversal & Decompression Bombs:** Reject `..`, absolute paths, drive prefixes, symlinks, excessive entry counts, and uncompressed size/ratio caps before streaming extraction.
- **Authenticated Image & OCR Access:** Keep originals and rendered images out of `public/` and unauthenticated static paths; enforce `require_roles` on FastAPI routes and proxy images server-side in Next.js without tokens in query strings.
- **Sensitive Data in Logs:** Never log extracted OCR full text, JWTs, or DB credentials.
- **Local Windows PostgreSQL on `5432`:** Process `postgres` (PID `8412`) on port `5432` was strictly untouched; all Phase 0 database/migration checks used isolated Docker PG16 on port `5433` (`eureka_migration_disposable`).

---

## 7. Repository Hygiene Report

| Area | Verified Observation | Risk / Impact | Recommended Action (With Approval) |
|---|---|---|---|
| **Dual App Trees** | Root `./src/`, `./tests/`, `./package.json`, `./Dockerfile`, `./docker-compose.vps.yml` duplicate/shadow `frontend/MCC/` and `backend/`. `next build` in `frontend/MCC` detected root `package-lock.json`. | Contributor & CI confusion (`frontend-test.yml` vs `frontend-ci.yml`). | Keep Newspaper strictly in `backend/` and `frontend/MCC/`; seek explicit approval before archiving/removing legacy root files. |
| **`.gitignore` Gaps** | `uv sync --frozen` created `backend/src/eureka_backend.egg-info/` (`*.egg-info/` was missing from `backend/.gitignore`). Root `.gitignore` ignores `*.txt` globally; `frontend/MCC/.gitignore` has `.env*` without `!.env.example`. Neither ignores `newspaper_storage/` or OCR model caches. | Untracked `.egg-info/` noise; risk of ignoring `requirements-ocr.txt` or committing local OCR assets. | Narrowly added `*.egg-info/` to `backend/.gitignore` in Phase 0 closure; add `!backend/requirements*.txt` and Newspaper benchmark/cache ignores only as needed in Phase 1/2. |
| **Lockfile Drift** | `backend/uv.lock` lacks `webauthn`, `pytest`, `pytest-asyncio` present in `backend/pyproject.toml` / `backend/requirements.txt`. | `uv sync --frozen` alone omits `webauthn` unless installed from `requirements.txt`. | Reconcile `uv.lock` with `pyproject.toml` only when authorized. |
| **Python Version Drift** | `.python-version` & CI = `3.11`; `backend/Dockerfile` & deployment runbooks = `3.12`. | Potential wheel/ABI divergence once OCR libs are added. | Confirm OCR wheel compatibility in Phase 1 and align runtime version after review. |
| **Environment Files** | No `.env` committed (`git ls-files` clean). `.env.example` / `.env.vps.example` are SAVI-oriented and omit EUREKA variables. | Onboarding ambiguity. | Document `NEWSPAPER_PIPELINE_ENABLED=false` and Newspaper env vars in `.env.example` in Phase 2. |

---

## 8. Discovered Commands & Baseline Verification Report (Phase 0)

### Discovered Project Commands
- **Backend Pytest Suite:** `backend\.venv\Scripts\python.exe -m pytest backend\tests\ -q --tb=short` (with `ENVIRONMENT=test`, `EUREKA_TEST_DB_URL` targeting PG16 port `5433`, `CELERY_TASK_ALWAYS_EAGER=true`, `COPILOT_ENABLED=true`, `PYTHONPATH=backend\src`, `PGCONNECT_TIMEOUT=5`, `NO_PROXY=127.0.0.1,localhost`).
- **Alembic Migration Head Check:** `cd backend && .venv\Scripts\alembic.exe -c alembic.ini current`
- **MCC Frontend Unit Tests:** `cd frontend\MCC && $env:NODE_OPTIONS='--experimental-strip-types'; npm test`
- **MCC Frontend Lint / Type-Check / Build:** `npm run lint` (`eslint .`), `npx tsc -p tsconfig.json --noEmit`, `npm run build` (`next build --webpack`)
- **Compose Config & Services:** `docker compose -f backend\docker-compose.yml config --quiet`, `docker compose -f backend\docker-compose.yml up -d postgres redis` (with `POSTGRES_PORT=5433`, `POSTGRES_DB=eureka_migration_disposable`)

### Phase 0 Four-Level Verification Record

| Test ID | Level | Test Objective | Command or Procedure | Expected Result | Actual Result | Evidence | Status |
|---|---|---|---|---|---|---|---|
| `P0-L1-01` | Level 1 | Verify local CLI & Python 3.11 / 3.12 compatibility | `python --version; uv --version; node --version; npm --version; docker --version`; `uv pip compile backend\requirements.txt --python-version 3.12` & `3.11` | Runtimes present; requirements resolve on 3.11 & 3.12 | CPython `3.11.17` & `3.12.15` provisioned via `uv`; `requirements.txt` resolved 85 pkgs (`3.12`) & 86 pkgs (`3.11`); Node `v26.7.0`, Docker `29.9.2` | `task-314` output | PASS |
| `P0-L1-02` | Level 1 | Python AST syntax integrity across all backend files | `python -c "import ast, pathlib; ..."` on `backend/**/*.py` | All `.py` files parse cleanly | `Parsed 135 Python files cleanly` | `task-145` output | PASS |
| `P0-L1-03` | Level 1 | Full 27-file backend `pytest` baseline | `backend\.venv\Scripts\python.exe -m pytest backend\tests\ -q --tb=short` (env pointing to PG16 `5433`, `NO_PROXY=127.0.0.1,localhost`, `PGCONNECT_TIMEOUT=5`) | All tests pass without unexplained failures | **288 passed, 1 skipped** (`test_hermes_live_service_opt_in` opt-in live daemon), **0 failed** in `98.98s` across all 27 files (incl. 38/38 Alembic migration tests, StGNN, Triton/ONNX) | `task-338` log | PASS |
| `P0-L1-04` | Level 1 | MCC Frontend unit test suite | `cd frontend\MCC; $env:NODE_OPTIONS='--experimental-strip-types'; npm test` | All suites pass | **88 passed, 0 failed** across `23` suites (`test_exit=0`) | `task-248` / `steps/248/output.txt` | PASS |
| `P0-L1-05` | Level 1 | MCC Frontend ESLint & TypeScript check | `npm run lint` & `npx tsc -p tsconfig.json --noEmit` in `frontend/MCC` | 0 lint errors, 0 TS errors | `eslint .`: **0 errors** (266 pre-existing warnings), `lint_exit=0`; `tsc --noEmit`: **0 errors**, `tsc_exit=0` | `task-248` / `steps/248/output.txt` | PASS |
| `P0-L1-06` | Level 1 | MCC Frontend production build | `cd frontend\MCC; npm run build` (`next build --webpack`) | Production bundle compiles | Exited `0`; generated 41 static/dynamic routes (incl. `/newspaper`) | `task-253` log | PASS |
| `P0-L2-01` | Level 2 | Docker Compose config validation & DB/Redis startup | `docker compose -f backend\docker-compose.yml config --quiet`; `up -d postgres redis` (`POSTGRES_PORT=5433`, `POSTGRES_DB=eureka_migration_disposable`) | Compose valid; PG16 (`5433`) & Redis (`6379`) healthy | `config` exited `0`; `eureka_postgres` (`pg_isready` ok) & `eureka_redis` (`PONG`) healthy | `task-256` + health check | PASS |
| `P0-L2-02` | Level 2 | Docker `api` image build (`backend/Dockerfile`) | `docker compose -f backend\docker-compose.yml build api` | API image builds on `python:3.12-slim` | **APPROVED ENVIRONMENTAL EXCEPTION — NOT APPLICATION BUILD VERIFIED**: BuildKit failed on `COPY --from=ghcr.io/astral-sh/uv:latest` with `tls: failed to verify certificate: x509: certificate signed by unknown authority` | `docker build` stderr | BLOCKED (Approved Exception) |
| `P0-L2-03` | Level 2 | Alembic migration state & PG16 `5433` schema verification | `.venv\Scripts\alembic.exe -c alembic.ini current` + `test_alembic_migrations.py` | At head `006_reconcile_ownership`; all 40 ORM tables verified | `006_reconcile_ownership (head)`; all 38 migration/ownership/security tests passed on PG16 `5433` | `task-338` + `alembic current` | PASS |
| `P0-L2-04` | Level 2 | Celery worker & Celery Beat startup + inspect readiness | Start `celery worker --pool=solo -Q default,quad_ingestion,irf_binding,processor,outbox`; wait for `ready.`; run `inspect ping`, `active_queues`, `registered`; start `celery beat` | Worker registers 5 queues & 15 tasks and responds to `inspect ping`; Beat starts cleanly | `inspect ping` -> `celery@LAPTOP-J7BSO6ND: OK (pong)` (`1 node online`, `ping_exit=0`); all 5 queues & 15 tasks verified via `inspect`; Beat stayed alive (`beat_alive=True`) | `task-359` & `task-323` logs | PASS |
| `P0-L3-01` | Level 3 | Live FastAPI Uvicorn smoke test (health, auth, RBAC, routes) | Start `uvicorn eureka.api.main:app` against PG16 `5433`; probe `/api/v1/health`, `/scoring/leaderboard` (unauth/auth), `/auth/token`, `/districts/MH-04/positions`, `/ticker` | Health reports `postgresql_16: online`; auth & RBAC routes return expected payloads | `/health` 200 (`postgresql_16: online`, `neo4j_graph: unreachable` as Neo4j not started); unauth leaderboard `401`; `/auth/token` `200`; auth leaderboard `200` (36 districts); `MH-04/positions` `200` (10); `/ticker` `200` (14) | `task-327` log | PASS |
| `P0-L3-02` | Level 3 | Live MCC Next.js production server smoke test | Start `npx next start -p 3005`; probe `/login`, `/newspaper`, `/dashboard`, `/api/auth/me` | Routes render HTTP 200 | Ready in `705ms`; `/login`, `/newspaper`, `/dashboard`, `/api/auth/me` all returned HTTP `200` | Next.js smoke log | PASS |
| `P0-L4-01` | Level 4 | Git working tree, secrets, migrations, & port `5432` protection | `git diff`, `git status`, `Test-Path *.db`, `docker compose down -v`, inspect port `5432` | Zero tracked edits, zero `.env`/`.db` leaked, `001`–`006` unchanged, port `5432` untouched | `git diff` empty; zero `.env` or `.db` files; `001`–`006` untouched; temp Docker containers/volumes cleaned up; port `5432` never targeted; untracked `eureka_backend.egg-info/` & `docs/features/` noted | `git status`, `git diff` | PASS |

---

## 9. Phase-Wise Four-Level Testing Plan & Implementation Roadmap

*(Every phase requires explicit approval before starting and must pass L1–L4 before proceeding.)*

1. **Phase 1 — OCR Feasibility Benchmark** *(Next Phase — awaiting review & approval)*
   - **Preconditions:** Work on `feature/newspaper-ingestion-ocr`; provision isolated OCR evaluation dependencies (PyMuPDF, Tesseract 5 `mar+eng`, PaddleOCR); obtain 3 authorized representative Marathi pages (dense multi-column Devanagari, Marathi-English mixed, photo/ad-heavy) with verified reference transcriptions.
   - **Scope:** Benchmark PyMuPDF text-layer heuristics + PaddleOCR vs Tesseract across original/grayscale/contrast/adaptive preprocessing; measure CER, WER, reading order, completeness, runtime, RAM/VRAM; finalize `BaseOCREngine` contract.
   - **L1–L4 Gates:** Text extraction & NFC unit tests (L1); PyMuPDF + OCR engine integration (L2); 3-page ground-truth CER/WER benchmark (L3); deterministic versioned report & image preservation on OCR failure (L4).
2. **Phase 2 — Database & Storage Foundation**
   - **Scope:** `NEWSPAPER_PIPELINE_ENABLED=false` config, 4 ORM tables (`newspaper_publications`, `newspaper_editions`, `newspaper_pages`, `newspaper_job_outbox`), additive Alembic `007_*` (with `migration_ownership.py` + `INTENTIONAL_RAW_GIN_INDEXES`), private `StorageBackend`.
   - **L1–L4 Gates:** Model/path unit tests (L1); disposable PG16 `5433` upgrade/downgrade + `pg_trgm` + storage I/O (L2); publication->edition->page->outbox creation (L3); `test_alembic_migrations.py`, `test_database_safety.py`, orphan cleanup, zero edits to `001`–`006` (L4).
3. **Phase 3 — Acquisition & Direct Upload**
   - **Scope:** `EditionBundle`, `BaseNewspaperAdapter`, `DirectUploadAdapter` (PDF/ZIP validation, SHA-256, manifest, idempotency).
   - **L1–L4 Gates:** Validator/hash unit tests (L1); upload->DB+storage tx integration (L2); valid PDF & ZIP ingestion E2E (L3); malformed PDF, ZIP path traversal, zip bomb limits, RBAC, zero calls to `quad_ingestion`/`irf_binding` (L4).
4. **Phase 4 — Outbox, OCR Worker & Recovery**
   - **Scope:** Dedicated `newspaper_ocr` queue, separate worker Dockerfile/compose service, outbox dispatcher (`SKIP LOCKED`), atomic page claims + leases, lease renewal, bounded retries, recovery sweep.
   - **L1–L4 Gates:** Dispatcher/claim/retry unit tests (L1); live PG `SKIP LOCKED` concurrency + Redis/Celery/Beat/Docker worker integration (L2); pending outbox -> OCR completion workflow (L3); duplicate delivery, worker crash, stale worker rejection, Neo4j `outbox_events` & general worker regression (L4).
5. **Phase 5 — API & MCC Frontend Integration**
   - **Scope:** Authenticated Newspaper FastAPI router, Next.js API proxy, `backendClient.ts` helpers, progressive `NewspaperScreen.tsx` wiring (publications, editions, page image viewer, OCR text, search, status/retry) preserving mock fallback.
   - **L1–L4 Gates:** Schema + React component tests (L1); API-PG-storage + RBAC + Next proxy integration (L2); full MCC user flow + search + retry (L3); unauthorized access (`401`/`403`), cross-edition isolation, existing MCC module regression (L4).
6. **Phase 6 — Authorized External Sources & Operational Hardening**
   - **Scope:** Local folder / authorized SFTP or publisher API adapter, atomic manifests, storage retention/housekeeping, monitoring, production security hardening checklist.
   - **L1–L4 Gates:** Adapter/manifest validation (L1); controlled SFTP/storage integration (L2); authorized sample edition E2E (L3); connection drops, partial/duplicate delivery, secret safety, regression (L4).
7. **Phase 7 — Optional Intelligence Enhancements** *(Only after Core Acceptance)*
   - **Scope:** User-requested Gemini summarization/translation/Q&A over stored OCR text only.
   - **L1–L4 Gates:** Prompt/grounding tests (L1); Gemini client integration (L2); E2E summary/Q&A (L3); core OCR/search works with Gemini disabled/failing (L4).

---

## 10. Safe Operation & Rollback Plan

1. Set `NEWSPAPER_PIPELINE_ENABLED=false` (API returns disabled state; dispatcher/worker tasks no-op).
2. Stop/scale down `newspaper_ocr_worker` container while keeping `api`, `celery_worker`, `celery_beat`, `postgres`, `redis`, `neo4j` running.
3. Preserve all `newspaper_*` PostgreSQL tables and stored asset files; do not run destructive drops on live data.
4. Revert `NewspaperScreen.tsx` to fallback mode if needed; inspect diagnostic logs (`last_error`, worker logs) before re-enabling.

---

## 11. Formal Phase 0 Closure & Approved Exception Record

- **Formal Phase 0 Status:** **COMPLETE WITH APPROVED EXCEPTION**
- **Current Branch & Base Commit:** `feature/newspaper-ingestion-ocr` branched cleanly from `main` (`0d576ab`); zero commits/pushes made; `backend/.gitignore` updated narrowly with `*.egg-info/` to exclude `backend/src/eureka_backend.egg-info/`.
- **Recorded Exception (`P0-L2-02`):**
  - **Classification:** `APPROVED ENVIRONMENTAL EXCEPTION — NOT APPLICATION BUILD VERIFIED`
  - **Failed Command:** `docker compose -f backend\docker-compose.yml build api`
  - **Exact TLS Error:** `failed to fetch anonymous token: Get "https://ghcr.io/token?scope=repository%3Aastral-sh%2Fuv%3Apull&service=ghcr.io": tls: failed to verify certificate: x509: certificate signed by unknown authority`
  - **Environment Responsible:** Local Docker Desktop BuildKit VM / host TLS proxy trust store when pulling `ghcr.io/astral-sh/uv:latest`.
  - **Compensating Verification:** Host CPython `3.11.17` baseline (`288 passed, 1 skipped`), `uv pip compile backend/requirements.txt --python-version 3.12` (85 packages resolved), `docker compose config --quiet`, live `postgres:16-alpine` (5433) + `redis:7-alpine` (6379), live Uvicorn FastAPI, Celery worker (`inspect ping` OK, 5 queues, 15 tasks) & Beat, and MCC Next.js test/lint/tsc/build/live checks.
  - **Remaining Limitation:** Host execution does not verify that `backend/Dockerfile` builds inside a Linux container.
  - **Release Requirement:** Retry `docker compose -f backend/docker-compose.yml build api` in a trusted CI or deployment environment before containerized release.
