# Phase 5D — Manual Newspaper Clipping & Phase 5C.2 Concern Closure

**Date:** 2026-12-21\
**Branch:** `feature/newspaper-ingestion-ocr`\
**Base HEAD:** `a18d90cd5e31d9329a31c7f14e0f3fb9892ed82c`\
**Status:** `COMPLETE WITH DOCUMENTED LIMITATIONS`

---

## 1. Phase 5C.2 Concern Resolution

### A1. Environment-Dependent Backend Settings Test Isolation
- **Root Cause:** `test_newspaper_phase2.py::test_l1_settings_feature_flag_default_disabled_and_fault_tolerant` failed during a combined test shell where `NEWSPAPER_STORAGE_ROOT` had been exported to a temp integration path.
- **Resolution:** Preserved `Settings.NEWSPAPER_STORAGE_ROOT == "./var/newspaper_assets"` and strict test assertions unchanged; isolated default-settings verification into a clean process-local run without exported runtime overrides (`1 passed, 8 deselected` in `3.37s`).

### A2. Corrupted Preview (`422 PREVIEW_CORRUPT`) Recovery & Clipping Guard
- Verified with a controlled `3200×4000` portrait PNG + corrupt 12-byte preview fixture against FastAPI (`422 PREVIEW_CORRUPT`) and live Chrome:
  - `Clip` button remains strictly disabled (`canClip === false`) while `imageState.error` (`PREVIEW_CORRUPT`, `PREVIEW_UNAVAILABLE`, `401/403`, or `<img>` `onError`) is active.
  - Right-hand OCR panel remains independently readable (`Native PDF Text`).
  - Clicking `Load Original` loads the valid `3200×4000` original (`200`), clears stale preview geometry, and enables `Clip` cleanly.

### A3. Component Integration Contract Matrix

| Component | Input | Output | Consumer | Verification Evidence |
|---|---|---|---|---|
| **Acquisition** | Direct upload / SFTP `EditionBundle` | Persisted edition/page rows + private asset + `newspaper_job_outbox` | Outbox dispatcher | `test_newspaper_phase3.py`, Phase 5C.2 PG16+Redis+Celery E2E |
| **Original Asset Persistence** | Validated upload + `pypdfium2` page bitmap | Atomic `pages/...png` + verified SHA-256 + CAS row update | Preview generator & API service | `test_newspaper_phase4d_rendering.py`, Phase 5C.2 PG16+Celery E2E (`28 passed` worker venv) |
| **Automatic Preview Creation** | Verified original PNG + SHA-256 (`processing.py`) | Bounded `3000 px` WebP `q=82` (`<orig>_p_<sha16>_3000.webp`) with RIFF/dim check | Metadata & image API | `test_newspaper_phase5c2_integration.py`, Phase 5C.2 Celery E2E (`2317×3000` WebP) |
| **Page Metadata** | `edition_id` / `page_id` + auth principal | Ordered `NewspaperPageMetadataDTO` (`preview_available`, `image_available`, `image_sha256`, `printed_page_number`) | MCC selection & `useNewspaperPageContent` | `test_newspaper_phase4e_api.py`, Chrome DevTools network traces |
| **Authenticated Image API** | `GET .../image?variant=preview|original` + JWT + district scope | Binary WebP/PNG + `X-Image-Width-Px`, `X-Original-Image-*`, `ETag`, `Cache-Control: private, no-store`, or `422 PREVIEW_CORRUPT` | Next.js `/api/newspaper/[...path]` | `test_newspaper_phase5c2_integration.py`, Phase 5D L2 HTTP proof (`200`/`422`/`403`) |
| **Next.js Proxy** | Same-origin browser request + session cookie / dev bridge + CSRF | Streamed image/JSON with redacted errors & sanitized headers | Typed `client.ts` | `tests/newspaper_client_and_proxy.test.mjs` (`14` tests) |
| **Browser Viewer** | `PageImageLoadState` + `NewspaperPageHandoff` | Single decoded `<img>` (preview-first or original) + zoom/fit/scroll state | Officer & clipping viewport handoff | `tests/newspaper_viewer_and_search.test.mjs`, Chrome L3 S1–S8 |
| **Clipping Viewport Handoff** | `NewspaperClippingViewportState` + live `getBoundingClientRect()` | Pure original pixel rect via `mapDisplayRectToOriginalPixels()` | `validateAndPrepareClipping()` | `tests/newspaper_viewer_and_search.test.mjs` + `tests/newspaper_clipping.test.mjs` |
| **Clipping Controller & Export** | Pointer drag / keyboard rect + `ClippingProvenanceSnapshot` | Reuse loaded `<img>` OR on-demand `?variant=original` -> crop-sized PNG `<canvas>` -> attribution modal & explicit download | Officer desktop download (`*_clip.png`) | `tests/newspaper_clipping.test.mjs` (`8 passed`), Chrome S1–S8 + on-disk PNG RGBA check |

---

## 2. Architecture & Design Decisions

### Why Browser-Side Cropping from Authoritative Original Images
- Reuses existing authenticated original delivery (`GET /api/newspaper/editions/{edition_id}/pages/{page_id}/image`) and pure coordinate mapper `mapDisplayRectToOriginalPixels()`, avoiding any backend crop endpoint, migration, job queue, or server storage mutation.
- Extracts pixels **strictly from the authoritative original**, never from reduced-resolution `3000 px` previews.
- **No duplicate download when viewing Original:** If `representation === 'original'` and the viewer's `<img>` element is decoded with matching dimensions, `clipCropper.ts` draws directly from the already-loaded `<img>` (`0` extra network requests).
- **Deferred original fetch on Preview:** Entering `Clip` mode or drawing a box issues `0` image requests; `?variant=original` is fetched once only after clicking `Create Clip` and verified against `originalImageSha256` and original dimensions.

### Coordinate Correctness & Rounding
- `normalizePointerDragToImageRect()` converts pointer `clientX`/`clientY` relative to `img.getBoundingClientRect()` into clamped `[0, width] × [0, height]` image-local CSS coordinates in all four drag directions without double-counting scroll offsets or DPR.
- `mapDisplayRectToOriginalPixels()` converts image-local bounds using independent `scaleX = origW / rect.width` and `scaleY = origH / rect.height`, flooring start edges and ceiling end edges (`Math.floor` / `Math.ceil`, clamped strictly to `[0, origW] × [0, origH]`).
- Confirming creation captures a provenance snapshot (`editionId`, `pageId`, `originalImageSha256`, dimensions); changing pages/editions, zooming, switching representations, or cancelling aborts active fetches, revokes temporary object URLs, and rejects stale/mismatched responses (`STALE_IDENTITY`, `ORIGINAL_MISMATCH`).

### Bounds & Memory Safety
- **Zero full-page `<canvas>` allocation:** Draws strictly `(sx, sy, sw, sh)` into a crop-sized canvas (`canvas.width = sw; canvas.height = sh`), exports lossless `image/png`, and zeroes canvas dimensions immediately in `toBlob` / `finally`.
- **Bounded limits (`frontend/MCC/src/lib/newspaper/clipping.ts`):**
  - `CLIPPING_MIN_CSS_SIDE_PX = 16`, `CLIPPING_MIN_ORIGINAL_SIDE_PX = 8`
  - `CLIPPING_MAX_SOURCE_SIDE_PX = 12_000`, `CLIPPING_MAX_SOURCE_PIXELS = 70_000_000` (covers `6250×10035` *Loksatta* broadsheets and `7914×6319` landscape spreads)
  - `CLIPPING_MAX_OUTPUT_SIDE_PX = 8_000`, `CLIPPING_MAX_OUTPUT_PIXELS = 16_000_000` (pre-allocation budget rejection via `OVERSIZED_SELECTION`)
  - Single concurrent clipping operation (`generationSeqRef` + `AbortController`)

### Source Attribution & Download
- `NewspaperClipPreviewModal.tsx` displays `Publication`, `Regional Edition`, `Date`, `Physical Page` (plus `Printed Page` only if non-empty real metadata exists), crop dimensions, original source dimensions, PNG size, SHA-256 prefix, and sanitized filename (`<publication>_<edition>_<YYYY-MM-DD>_page-NN_clip.png`).
- Downloads occur only on explicit user button click via a temporary `blob:` `<a download>`.

---

## 3. Verification Evidence Summary

1. **Level 1 & Level 2 (`tests/newspaper_clipping.test.mjs`):** `8 passed, 0 failed` (`1.36s`), including deterministic 4-quadrant RGBA PNG extraction from `100×50` preview -> `200×100` original (`100×50` exact Green pixel match `(20, 200, 40, 255)`), zero-refetch original reuse, version mismatch rejection, and late-cancellation object URL revocation.
2. **Level 2 Live Stack (Ephemeral PG16 `5433` + FastAPI `18058`):** Verified `3200×4000` portrait preview/original (`200`), `4000×3200` landscape, `3957×6319` broadsheet, `422 PREVIEW_CORRUPT` + recovered original (`200`), and Palghar `MH-03` `403` RBAC isolation.
3. **Level 3 Interactive Browser Acceptance (`http://127.0.0.1:13058/newspaper`):**
   - **S1 & S2:** Verified zero `/image` fetch on entering Clip mode, on-demand original fetch on confirmation, `1294×1256 px` Green crop preview, attribution filename `lokmat_mumbai-city_2026-12-21_page-01_clip.png`, Chrome download initiation, and physical on-disk PNG verification (`PNG`, `RGBA`, `1294×1256`, `36,638 bytes`, center RGB `(30, 175, 75, 255)`). Note: Chrome DevTools stalled after triggering Chrome's download flow, so S3–S8 ran cleanly in a second bounded session without repeating `<a download>`.
   - **S3–S8:** Original reuse (`0` new `/image` fetches), zoomed `4000×3200` landscape clip (`2000×1120 px`), selection reset on Page `2 -> 3`, `3957×6319` high-res modest clip (`1983×2211 px`), Pune `422 PREVIEW_CORRUPT` recovery (`Clip` disabled -> `Load Original` -> clip enabled, OCR preserved), and Marathi `मराठी (MR)` toolbar/overlay (`1440×900` + `390×844` mobile) all passed with zero JS/React runtime errors.
4. **Level 4 Regression:**
   - Frontend unit tests (`newspaper_clipping`, `newspaper_viewer_and_search`, `newspaper_selection`, `newspaper_client_and_proxy`): **`53 passed, 0 failed`** (`2.91s`).
   - `npx tsc --noEmit`: **`0` errors**.
   - `npx eslint` on Newspaper files: **`0` errors, `0` warnings**.
   - `npm run build` (`NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, `NEWSPAPER_INTEGRATION_ENABLED=true`): **`41/41` routes compiled** (`exit 0`).
   - Clean backend A1 test (`test_l1_settings_feature_flag_default_disabled_and_fault_tolerant` with unset override): **`1 passed, 8 deselected`** (`3.37s`).

---

## 4. Documented Limitations

1. Live Chrome verification used synthetic high-resolution PNG fixtures up to `3957×6319 px` (`25.0 MP`); `6250×10035 px` (*Loksatta*) live broadsheet browser clipping stress testing was not re-executed on this laptop (`62.7 MP` allowed in pure bounds & tested in L1 logic).
2. Uncollapsed MCC left desktop sidebar overlapped the left content edge slightly when resizing an already-open session down to `390×844` mobile viewport (shared portal layout behavior outside Newspaper files).
3. Persistent clipping DB records/sharing, automatic article detection, and ordinary browser `maha_backend_token` login remain out of scope / deferred.
