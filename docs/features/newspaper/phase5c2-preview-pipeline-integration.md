# Phase 5C.2 — Automatic Preview Pipeline Integration & Final Image Delivery Closure

**Date:** 2026-12-21\
**Branch:** `feature/newspaper-ingestion-ocr`\
**Base HEAD:** `a18d90cd5e31d9329a31c7f14e0f3fb9892ed82c`\
**Status:** `COMPLETE WITH DOCUMENTED LIMITATIONS`

---

## 1. Objective & Architectural Placement

Phase 5C.1 verified the standalone `generate_and_store_page_preview()` helper (`3000 px` longest side, WebP `quality=82`) and authenticated `?variant=preview|original` delivery, leaving automatic worker execution deferred. Phase 5C.2 closes that gap cleanly inside `NewspaperPageProcessor.execute_page_extraction()`:

```
Newspaper acquisition (DirectUpload / SFTP)
  -> NewspaperAcquisitionService -> newspaper_job_outbox
  -> Celery worker (-Q newspaper_ocr) -> process_newspaper_page_task
       1. claim_page() CAS
       2. ensure_page_rendered() -> persist_rendered_image() CAS
       3. execute_page_extraction() [outside DB lock]:
            -> verify_available_assets() (SHA-256 original check)
            -> generate_and_store_page_preview(..., overwrite=False, best_effort=True)
            -> NativePDFTextExtractor OR BaseOCREngine (PaddleOCR / Mock / Document AI)
       4. persist_success() / persist_failure() CAS
  -> Authenticated FastAPI /api/v1/newspaper/... -> Next.js Proxy -> MCC Newspaper Viewer
```

### Why `execute_page_extraction()` Is the Correct Integration Point

Placed directly after `self.verify_available_assets(storage, active_request)` and before `NativePDFTextExtractor` and `BaseOCREngine`:

1. Covers **all** page paths uniformly: PDF-rendered pages, image-origin ZIP pages, OCR retries, native `PDF_TEXT` early returns, and post-render OCR failures (the preview remains available even if OCR fails afterward).
2. Runs **outside** database row locks (compatible with `300s` worker lease).
3. Respects strict CAS ownership: stale workers fail `persist_rendered_image()` (`StaleRenderClaimError`) before reaching `verify_available_assets()`, preventing stale workers from overwriting newer previews.
4. Isolates preview failures (`best_effort=True`): any preview encoding/storage exception logs a warning and never fails OCR extraction or page persistence.
5. Leaves legacy `outbox_events` (Neo4j), QUAD ingestion, IRF binding, and migrations `001–007` untouched.

---

## 2. Implemented Changes

| Component | File | Summary |
|---|---|---|
| Worker preview hook | `backend/src/eureka/newspaper/processing.py` | Calls `generate_and_store_page_preview(storage, original_image_key=..., original_sha256=..., overwrite=False, best_effort=True)` inside `execute_page_extraction()` after asset verification. |
| WebP integrity & reuse | `backend/src/eureka/newspaper/rendering.py` | Added `PREVIEW_PROFILE_ID = "webp_q82_v1"` and `is_valid_webp_preview_bytes(payload, verify_decode=False)` (RIFF header, exact `riff_size + 8 == len(payload)` byte completeness, parsed canvas dimensions, optional Pillow `verify()`). `generate_and_store_page_preview()` regenerates invalid cached previews when `overwrite=False`. |
| API delivery check | `backend/src/eureka/newspaper/api_service.py` | `get_page_image(..., variant="preview")` rejects corrupt/truncated WebP preview bytes via `PREVIEW_CORRUPT` (HTTP `422`) instead of streaming broken bytes. |
| Selective CLI backfill | `backend/src/eureka/newspaper/previews.py` | Bounded operator command `python -m eureka.newspaper.previews generate-previews --edition <uuid> [--page N] [--limit 12] [--max-side 3000] [--quality 82] [--dry-run] [--overwrite]`. Enforces `1 <= limit <= 100`, verifies original SHA-256, repairs missing/corrupt previews idempotently, and never triggers OCR or mutates page/outbox state. |
| Frontend fallback hardening | `frontend/MCC/src/lib/newspaper/selection.ts`, `frontend/MCC/src/components/portal/newspaper/NewspaperPageViewer.tsx` | Maps `PREVIEW_CORRUPT` (`canRetry: false`), renders standalone `Load Original` recovery for both API errors (`PREVIEW_UNAVAILABLE` / `PREVIEW_CORRUPT`) and browser `<img>` decode (`onError`) failures, and suppresses contradictory `View Original` / `Use Preview` toolbar controls during image error states. |
| Verification suites | `backend/tests/test_newspaper_phase5c2_integration.py`, `frontend/MCC/tests/newspaper_viewer_and_search.test.mjs` | Covers L1/L2 automatic worker preview creation, stale worker isolation, corrupt preview detection/regeneration, CLI backfill bounded idempotency, OCR fault isolation, and frontend `PREVIEW_CORRUPT` mapping. |

---

## 3. End-to-End Integration Verification

### Level 1 & Level 4 Automated Tests

- **Targeted Phase 5C.1 + 5C.2 Backend Tests (`.venv`):** `8 passed, 0 failed` (`3.92s`).
- **Full Newspaper Backend Suite Against Disposable PG16 (`127.0.0.1:5433`, 17 files):**
  - Isolated worker venv (`%LOCALAPPDATA%\eureka-newspaper-worker-test-venv` with `pypdfium2` + `Pillow` + `celery`): **`28 passed, 0 failed, 0 skipped`** (`44.49s`).
  - Main `.venv` (`psycopg2` + FastAPI + PG16 `5433`): **`125 passed, 5 skipped, 1 env-override failure`** on `test_l1_settings_feature_flag_default_disabled_and_fault_tolerant` caused by shell `$env:NEWSPAPER_STORAGE_ROOT` exported for test storage. Standalone clean rerun of `test_newspaper_phase2.py` without `NEWSPAPER_STORAGE_ROOT`: **`5 passed, 4 skipped`** (PG16 skipped without `EUREKA_TEST_DB_URL`), confirming `Settings().NEWSPAPER_STORAGE_ROOT == "./var/newspaper_assets"`.
- **Frontend Unit Tests:** `node --experimental-strip-types --test tests/newspaper_viewer_and_search.test.mjs tests/newspaper_selection.test.mjs tests/newspaper_client_and_proxy.test.mjs` -> **`45 passed, 0 failed`** (`1.59s`).
- **TypeScript & ESLint:** `npx tsc --noEmit` -> `0` errors; `npx eslint` on all Newspaper UI/lib/proxy files -> `0` errors, `0` warnings.
- **Production Next.js Build:** `npm run build` (`NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, `NEWSPAPER_INTEGRATION_ENABLED=true`) -> **`41/41` routes compiled** (`exit 0`).

### Level 2 Real Worker + PostgreSQL 16 + Redis + FastAPI Verification

Executed end-to-end with disposable `postgres:16-alpine` (`5433`), `redis:7-alpine` (`6389`), `alembic upgrade head`, Uvicorn (`18058`), and a non-eager Celery worker (`-Q newspaper_ocr --concurrency=1 --prefetch-multiplier=1 --pool=solo`):

1. Acquired 2-page US-Letter (`612×792 pt`, rendered `2550×3301 px` PNG) *Lokmat Mumbai City* (`2026-12-21`) via `DirectUploadAdapter` + `NewspaperAcquisitionService.register_bundle()`.
2. Dispatched pending rows via `NewspaperOutboxDispatcher` through Redis to Celery (`p5c2_worker`).
3. Both pages completed (`attempt_count=1`, `edition_status=COMPLETED`, outbox rows `PROCESSED`, `outbox_events` count `0`).
4. Previews were generated **automatically** for both pages without manual intervention (`2317×3000` WebP, `37,178 B` & `37,646 B` vs `78,728 B` & `78,076 B` PNG originals).
5. Authenticated HTTP `/api/v1/newspaper/editions/{ed}/pages/{pg}/image?variant=preview` and `?variant=original` returned `200` with `image/webp` / `image/png`, distinct ETags, exact `X-Image-Width-Px`/`X-Original-Image-*` headers, `X-Original-Image-Sha256`, `Content-Length`, and `Cache-Control: private, no-store`.
6. Palghar (`MH-03`) received `403` on both `?variant=preview` and `?variant=original` for Pune (`pune`).
7. Deleting Page 2's preview tested CLI recovery: `--dry-run` (`would_generate=1, skipped_valid=1`), first apply (`generated=1, skipped_valid=1`), second apply (`generated=0, skipped_valid=2`), leaving `attempt_count=1` and `status=COMPLETED` unchanged.
8. Injecting a preview fault during real worker processing on Pune Page 1 logged `Best-effort page preview generation skipped` while still committing `COMPLETED` OCR + original rendered PNG.

### Level 3 Interactive Browser Acceptance (`http://127.0.0.1:13058/newspaper`)

Verified via bounded Chrome DevTools session signed in as `State DG Admin`:

- **S1 Auto-Preview First (PASS):** Selected *Lokmat* → `Mumbai City` → `2026-12-21` → `Page 1`; requested `?variant=preview` (HTTP `200`, `image/webp`, `2317×3000`), displayed `Preview` badge and `View Original`.
- **S2 Toggle Original / Preview (PASS):** Clicking `View Original` requested original image (HTTP `200`, `image/png`, `2550×3301`), displayed `Original` and `Use Preview`; clicking `Use Preview` switched back cleanly to `?variant=preview`.
- **S3 OCR Panel Independence (PASS):** `Placeholder Text Hidden` displayed cleanly for `MOCK` provenance while page image stayed visible.
- **S4 Preview-Absent Fallback (PASS):** Switched to `Pune` (`preview_available=false`); viewer loaded original (`2550×3301`) directly with zero wasted `?variant=preview` 404 probes.
- **S5 Rapid Navigation (PASS):** `Page 1 → Page 2 → Page 1` loaded Page 2's auto-generated `?variant=preview` (`200`) and returned cleanly with zero errors.
- **S6 Marathi Toolbar at `1440×900` (PASS):** Switched UI to `मराठी (MR)`; `मूळ आकार` Reset button and toolbar rendered cleanly on one line with zero clipping/truncation and zero console errors.

---

## 4. Documented Limitations & Deferred Scope

1. **Dense `6250×10035` *Loksatta* Browser Stress Test:** Retained from Phase 5C.1 benchmark evidence (`89.6%` WebP byte reduction verified offline; not re-executed live in Chrome during Phase 5C.2).
2. **Production Marathi OCR Accuracy:** Pilot human GT remains `0/24 VERIFIED`; production engine selection and Document AI verification remain deferred.
3. **Production Browser Login Cookie:** Ordinary `/api/auth/login` still issues `maha_auth_token` without `maha_backend_token` (shared auth owned externally; L3 used `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=true`).
4. **Manual Rectangular Clipping UI & Persistence:** Deferred to Phase 5D (`NewspaperClippingViewportState` + `mapDisplayRectToOriginalPixels()` contract preserved).
