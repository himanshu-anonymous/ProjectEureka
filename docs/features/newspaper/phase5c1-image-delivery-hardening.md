# Project EUREKA — Phase 5C.1: Image Delivery Optimization, Viewer Hardening & Clipping Readiness

**Status:** `COMPLETE WITH DOCUMENTED LIMITATIONS` *(dual-resolution `3000 px WebP` preview pipeline, multi-format header dimension parsers, representation provenance headers, preview-first viewer with explicit `View Original`/`Use Preview` toggle, `ASSET_UNAVAILABLE`/`PREVIEW_UNAVAILABLE` error classification, Marathi `मूळ आकार` Reset fix, pure Phase 5D `mapDisplayRectToOriginalPixels()` coordinate mapper, live PG16/FastAPI HTTP verification, live Chrome verification incl. *Lokmat* `3957×6319`, *Maharashtra Times* `3300×2575` landscape, and *Loksatta* `6250×10035` dense broadsheet, backend `13 passed / 1 skipped`, worker real Pillow preview `PASS`, frontend `45 passed`, `tsc` `0`, `eslint` `0/0`, and production `next build` `41/41` all passed; Check 7 Marathi screenshot & Check 8 in-browser Palghar check paused per user request, ordinary production `maha_backend_token` issuance remains external, and `7914×6319` real spread not locally available)*\
**Branch:** `feature/newspaper-ingestion-ocr`\
**Committed `HEAD`:** `a18d90cd5e31d9329a31c7f14e0f3fb9892ed82c` (unchanged; zero stages/commits/pushes)\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-21\

---

## 1. Root Issues Investigated (Confirmed vs Hypotheses)
- **Confirmed:** Full-resolution original PNGs (`4.5–12.0 MB` compressed; `32–239 MiB` uncompressed RGBA) were fetched on every page switch under `Cache-Control: private, no-store`.
- **Confirmed:** `parse_png_dimensions()` only handled `.png`; JPEG/WebP headers were unsupported.
- **Confirmed:** `NewspaperPageMetadataDTO` lacked `preview_available` before downloading images.
- **Confirmed:** `proxy.ts` allowed zero query params on `/image` and did not forward representation/original-dimension headers.
- **Confirmed:** `classifyNewspaperError()` turned `404 ASSET_UNAVAILABLE` into generic copy referencing `NEWSPAPER_PIPELINE_ENABLED`.
- **Confirmed:** Marathi `Reset` toolbar label clipped as `मूळ` inside `1440×900` toolbar.
- **Confirmed (config documentation):** `backendClient.ts` consumes `BACKEND_URL` / `FASTAPI_BACKEND_URL` (NOT `BACKEND_INTERNAL_URL`).
- **Hypothesis NOT confirmed as GPU OOM:** Previous Chrome accessibility-tree timeouts were primarily observed alongside slow Next.js dev Fast Refresh rebuilds (`20–22s` HMR cycles) and heavy automation polling — loading the `6250×10035` original PNG directly in Chrome succeeded without crashing or freezing!

---

## 2. Sequential Preview Benchmark (Zero New Dependencies)
Executed sequentially using existing `Pillow 13.0.0` (`WEBP: True`, `JPEG: True`) inside `%LOCALAPPDATA%\eureka-newspaper-worker-test-venv` on authorized local assets:

| Sample | Original | 2000 px WebP (`q=82`) | 2000 px JPEG (`q=82`) | **3000 px WebP (`q=82`) [Selected]** | 3000 px JPEG (`q=82`) |
|---|---|---|---|---|---|
| *Lokmat* P1 portrait | `3957×6319`, `10,593,104` B (`95.4 MiB` RGBA) | `1252×2000`, `515,268` B (`-95.1%`, `9.6 MiB`, `1075 ms`) | `711,521` B (`-93.3%`, `580 ms`) | **`1879×3000`, `881,448` B (`-91.7%`, `21.5 MiB` `-77.5%`, `1857 ms`)** | `1,301,278` B (`-87.7%`, `691 ms`) |
| *Loksatta* P10 dense | `6250×10035`, `12,020,426` B (`239.3 MiB` RGBA) | `1246×2000`, `688,558` B (`-94.3%`, `9.5 MiB`, `1998 ms`) | `900,902` B (`-92.5%`, `1391 ms`) | **`1868×3000`, `1,247,108` B (`-89.6%`, `21.4 MiB` `-91.1%`, `2775 ms`)** | `1,725,298` B (`-85.6%`, `1597 ms`) |
| *MT* P10 real landscape | `3300×2575`, `4,521,609` B (`32.4 MiB` RGBA) | `2000×1561`, `298,812` B (`-93.4%`, `11.9 MiB`, `782 ms`) | `464,303` B (`-89.7%`, `362 ms`) | **`3000×2341`, `506,254` B (`-88.8%`, `26.8 MiB` `-17.3%`, `1099 ms`)** | `850,054` B (`-81.2%`, `375 ms`) |

- **Visual readability inspection (`read_file` side-by-side crops):** At `2000 px`, small Devanagari matras and dense *Loksatta* classified digits softened slightly. At **`3000 px` WebP (`q=82`)**, both headlines and dense tiny body text stayed crisply readable while cutting transfer **`~89–92%`** and dense broadsheet RGBA memory **`91.1%`** (`239.3 → 21.4 MiB`).

---

## 3. Architecture & Changes Made
- **Storage (`storage.py`):** Added `".webp"` to `ALLOWED_EXTENSIONS` and deterministic `build_page_preview_key(original_image_key, original_sha256, max_side_px=3000)` bound to `original_sha256[:16]` (automatic zero-migration invalidation whenever the original changes).
- **Rendering & Headers (`rendering.py`):** Added stdlib `parse_jpeg_dimensions()`, `parse_webp_dimensions()` (`VP8X`/`VP8L`/`VP8 `, 25-byte `VP8L` minimum fixed), `parse_image_dimensions()`, stat-only `get_page_preview_key_if_present()`, and lazy-Pillow `generate_and_store_page_preview()` (atomic writes, reuse existing, best-effort isolation, zero OCR execution). TIFF fast header parsing intentionally returns `(None, None)`.
- **Contracts, Service & Router (`api_contracts.py`, `api_service.py`, `api_router.py`):**
  - Added optional `preview_available`, `preview_content_type` to `NewspaperPageMetadataDTO` (stat-only check; zero full-image reads during listing).
  - Extended `GET .../image` with optional `variant=original|preview` (default `original`), RBAC parity (`ACCESS_PAGE_IMAGE`), `400 VALIDATION_ERROR` on invalid variant, `404 PREVIEW_UNAVAILABLE` when absent, and headers: `X-Image-Representation`, `X-Original-Image-Sha256`, `X-Original-Image-Width-Px`, `X-Original-Image-Height-Px`, `X-Preview-Available`.
- **Proxy & Client (`proxy.ts`, `types.ts`, `client.ts`):** Allowlisted `variant` on `page_image` only, forwarded the 5 representation headers, kept `private, no-store` and `nosniff`, and supported optional `variant` inside `getPageImageUrl()`/`getPageImage()`.
- **Viewer, Error Copy & Coordinate Mapper (`viewer.ts`, `useNewspaperPageContent.ts`, `NewspaperPageViewer.tsx`, `NewspaperLiveBrowser.tsx`, `selection.ts`):**
  - Default reads load `?variant=preview` **only** when `preview_available === true`; otherwise load `original` directly (zero `404` probe). Explicit **`View Original` / `Use Preview`** toggle never downloads both representations simultaneously.
  - Zoom/fit stays anchored to original pixel dimensions so toggling stays seamlessly framed.
  - Fixed Marathi Reset button (`मूळ आकार`, `whitespace-nowrap shrink-0`).
  - Added pure **`mapDisplayRectToOriginalPixels()`** for Phase 5D (client vs image space without double-counting scroll or DPR, independent `scaleX`/`scaleY` for preview rounding & CSS caps, boundary clamping, invalid/zero/NaN/out-of-bounds/stale-identity rejection).
  - Fixed `classifyNewspaperError()` to handle `ASSET_UNAVAILABLE` and `PREVIEW_UNAVAILABLE` cleanly without mentioning `NEWSPAPER_PIPELINE_ENABLED`.
- **New Test File:** `backend/tests/test_newspaper_phase5c1_preview.py`; extended `frontend/MCC/tests/newspaper_viewer_and_search.test.mjs`.

---

## 4. Four-Level Verification Evidence

| Level / Check | Exact Command / Setup | Result | Time / Exit |
|---|---|---|---|
| **L1/L2 Backend pytest** | `backend\.venv\Scripts\python.exe -m pytest backend/tests/test_newspaper_phase5c1_preview.py backend/tests/test_newspaper_phase4d_rendering.py -q` | **`13 passed, 1 skipped`** (`pypdfium2` skip in API venv) | `10.00s` / `RC=0` |
| **L2 Worker Real Pillow** | `eureka-newspaper-worker-test-venv` on real *Lokmat* `3957×6319` PNG | **`REAL_PREVIEW_OK` (`1879×3000`, `881,448` B, `reused=True`)** | `7.64s` / `RC=0` |
| **L2 Live PG16 + FastAPI HTTP** | `run_p5c1_stack.py` (`127.0.0.1:5433` / `18057`) | Preview/original `200`, headers exact, ETag differs, `orig_sha_matches=true`, P4 `404 PREVIEW_UNAVAILABLE`, invalid variant `400`, Palghar on Pune **`403` preview & `403` original**, `>30d` search `400`, historical `2026-11-15` cross-date hit `200` (`count=1`, `page=2`) | `LIVE_HTTP_CHECKS_OK=true` |
| **L3 Browser (Chrome)** | Single bounded `browser` verifier on `127.0.0.1:13057` | Checks `1–4, 5a, 5c, 6` **PASS** (*Lokmat* preview+toggle, *MT* `3300×2575` landscape preview, *Loksatta* `6250×10035` preview + full-res original, P4 fallback, P6 failed OCR, rapid `1→2→4→1`). P5 first load skipped `/image`, second visit `Check Again` triggered expected `404 ASSET_UNAVAILABLE` (misleading copy fixed post-run in `selection.ts`). Checks `7` (Marathi screenshot) & `8` (in-browser Palghar) **not completed (paused per user request)**. | Stack cleaned (`P5C1_STACK_CLEANED=true`) |
| **L4 Frontend Node (3 files)** | `node --experimental-strip-types --test tests/newspaper_viewer_and_search.test.mjs tests/newspaper_selection.test.mjs tests/newspaper_client_and_proxy.test.mjs` | **`45 passed, 0 failed, 0 skipped`** | `1.07s` / `RC=0` |
| **L4 TypeScript** | `npx tsc --noEmit` | **`0` errors** | `19.43s` / `RC=0` |
| **L4 ESLint (9 files)** | `npx eslint <9 modified/tested 5C.1 files>` | **`0` errors, `0` warnings** | `14.85s` / `RC=0` |
| **L4 Production Build** | `npm run build` (`next build --webpack`, process-local flags `true`) | **`PASS` (`41/41` routes; pre-existing `jose` & `middleware` warnings only)** | `62.55s` / `RC=0` |

---

## 5. Remaining Limitations & Protected Boundaries
- Ordinary production login `maha_backend_token` issuance (platform team), GPU worker container validation, Marathi `0/24` GT engine selection, real `7914×6319` landscape spread, and `Check 7/8` visual re-checks remain open/deferred.
- Deployment configuration: document `BACKEND_URL` / `FASTAPI_BACKEND_URL` (`BACKEND_INTERNAL_URL` is unused by `backendClient.ts`).
- Manual clipping UI/export/storage remains strictly **Phase 5D**.
