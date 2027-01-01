# Project EUREKA — Phase 5C: Newspaper Image Viewer, OCR Text Integration & Marathi Search

**Status:** `COMPLETE WITHIN APPROVED SCOPE` *(all authorized viewer, text panel, Marathi search, cross-edition navigation, realistic `3957×6319` image verification, S7 defect fix, S9/S11 browser checks, L4 regression `65/65`, `tsc` `0`, `eslint` `0/0`, and production `next build` `41/41` passed; ordinary production login `maha_backend_token` issuance, native `<input type="date">` browser automation for `>30d`/cross-date Archive inputs, and Phase 5D manual clipping remain separate/deferred)*\
**Branch:** `feature/newspaper-ingestion-ocr`\
**Phase Starting HEAD (`PHASE_BASE_HEAD`):** `a18d90cd5e31d9329a31c7f14e0f3fb9892ed82c`\
**Historical Base Commit:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-21\

---

## 1. File Inventory & Responsibilities

### New Phase 5C Files (10 total: 9 code/test + 1 doc)
| File | Responsibility |
|---|---|
| `frontend/MCC/src/lib/newspaper/viewer.ts` | Pure zoom/fit calculations (`fit-width`, `fit-page`, `custom`), bounded CSS dimensions (`VIEWER_MAX_RENDERED_SIDE_PX = 16000`), header-vs-decoded dimension verification, RGBA memory estimator, independent text availability classifier, NFC-safe plain-text exact-match highlighter (`splitTextForHighlight`), `NewspaperClippingViewportState` contract for Phase 5D. |
| `frontend/MCC/src/lib/newspaper/search.ts` | Pure search state/reducer, request parameter builder (`current_edition`, `current_page`, `archive` with `archiveFilter: 'all' \| 'publication' \| 'edition'`), `<=30d` inclusive calendar-day validation without TZ shift, `page_id` deduplication, explicit `fuzzy` boolean preservation, and `SEARCH_TIMEOUT` error classification. |
| `frontend/MCC/src/lib/newspaper/useNewspaperPageContent.ts` | Independent cancellation-safe hooks for authenticated binary image retrieval (`getPageImage()` → single object URL with strict revocation) and extracted OCR text (`getPageText()`). Avoids synchronous `setState` in effects and tracks `{ ownerKey, reloadKey }`. |
| `frontend/MCC/src/lib/newspaper/useNewspaperSearch.ts` | Explicit-submission search hook (Enter or Search button only; never keystroke-triggered) with `AbortController`, `RequestGuard`, and bounded `Load More` pagination. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperPageViewer.tsx` | Authenticated static `<img>` broadsheet viewer with `Fit Width`, `Fit Page`, `−`, `%`, `+`, `Reset`, keyboard shortcuts (`+`/`-`/`0`), vertical/horizontal scrolling inside a bounded viewport, page-switch scroll/zoom reset, decoded dimension verification, and optional `onViewportChange` Phase 5D hook. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperTextPanel.tsx` | `React.memo`-isolated plain-text OCR panel preserving Devanagari matras, conjuncts, numerals, and line breaks (`whitespace-pre-wrap select-text`), source provenance header, unverified-accuracy disclaimer (`accuracy_verified === false`), clipboard Copy with `aria-live` feedback, and independent error/pending/processing/failed/`mock_hidden` states. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperSearch.tsx` | Bilingual search bar with Marathi/English input, Scope selector (`Current Edition`, `Current Page`, `Archive`), Archive Filter (`All Publications`, `Current Publication`, `Current Pub & Region`), optional `Include similar spellings` (`fuzzy`) checkbox defaulting to `false`, and Archive `From`/`To` date inputs. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperSearchResults.tsx` | Source-attributed hit list (`publication_name`, `edition_code`, `publish_date`, `Page N`, `Exact match` / `Similar spelling`, effective date window banner), Load More pagination, empty/timeout/error states, and persistent visibility across clicks. |
| `frontend/MCC/tests/newspaper_viewer_and_search.test.mjs` | L1/L2 unit & reducer integration tests covering zoom/clamping/memory/dimension checks, OCR text states, Marathi NFC & XSS-safe highlighting, search params & Archive filters, `>30d` validation, pagination dedup, `SEARCH_TIMEOUT`, and cross-edition Page 10 navigation. |

*(Exact counts: `10` new untracked files including this doc + `6` modified tracked files = `16` total working-tree entries.)*

### Modified Phase 5C Files (6 total: 4 code + 2 docs)
- `frontend/MCC/src/lib/newspaper/selection.ts`: Added `pendingTargetEditionId`, `pendingTargetPageId`, and `NAVIGATE_TO_SEARCH_RESULT` so cross-edition/cross-date/cross-publication hits (even outside the initial 500 cached rows) jump directly to the exact `page_id` without resetting to Page 1.
- `frontend/MCC/src/lib/newspaper/useNewspaperSelection.ts`: Exposed `navigateToSearchResult()` and skipped redundant targeted date lookups while `pendingTargetEditionId !== null`.
- `frontend/MCC/src/components/portal/newspaper/NewspaperSelectionBar.tsx`: Removed temporary `Live Browse (5B)` pill and developer-only subtitle copy.
- `frontend/MCC/src/components/portal/newspaper/NewspaperLiveBrowser.tsx`: Replaced the temporary Phase 5B debug metadata card (raw UUIDs, `On image load (5C headers)`) with the responsive side-by-side reading workspace (`NewspaperSearch`, `NewspaperSearchResults`, `NewspaperPageNavigation`, `NewspaperPageViewer`, `NewspaperTextPanel`), hiding search results when `isAuthBlocked`.
- `docs/features/newspaper/decision.md`, `docs/features/newspaper/flow.md`, `docs/features/newspaper/phase5c-viewer-ocr-search.md`.

### Existing Components Reused Unchanged
- `NewspaperScreen.tsx` (feature-gated `isNewspaperClientEnabled()` wrapper; legacy mock untouched).
- `NewspaperPageNavigation.tsx` (keyboard tabs, physical numbering, spread/supplement badges).
- `src/lib/newspaper/client.ts`, `config.ts`, `types.ts`, `proxy.ts`, `src/app/api/newspaper/[...path]/route.ts`.
- `MaterialIcon.tsx`, `Skeleton.tsx`, `useDashboardStore()`.

---

## 2. Architecture & Design Highlights
- **Single-Request Binary Image Retrieval:** Uses `getPageImage()` once per selected page, wraps the `Blob` in a single `URL.createObjectURL()`, renders plain `<img>` (bypasses Next.js image optimizer and Base64), revokes superseded object URLs on page switch/clear/unmount, and skips doomed `404` fetches when `pageMeta.image_available === false`.
- **Independent Image & OCR States:** Failure or delay in `/image` never hides readable text; `FAILED`/`PROCESSING`/`PENDING` OCR or hidden mock outputs (`pageMeta.is_mock && !textDto.ocr_text_available`) never hide the rendered newspaper image.
- **Marathi Typography & Safe Rendering:** Plain text via React text nodes (`splitTextForHighlight` uses NFC normalization + index-safe literal slicing — zero `dangerouslySetInnerHTML`, zero regex ReDoS). Displays `"Automatically extracted text. Verify important details against the original newspaper."` whenever `accuracy_verified !== true`.
- **Explicit Search & Cross-Edition Navigation:** Zero keystroke auto-queries. Default `fuzzy=false`. `Current Edition` and `Current Page` send `edition_id` so historical editions bypass the backend's 7-day archive default. `Archive` defaults to `All Publications` (omits `publication_code`/`edition_code`) with explicit optional filters (`Current Publication`, `Current Pub & Region`). Clicking a hit pins `(editionId, pageId)` until `DETAIL_LOAD_SUCCESS` resolves exact Page 10 (never inferred from page number).

---

## 3. Confirmed Defects Discovered & Fixed

| Defect | Layer | Root Cause | Fix Applied | Verification |
|---|---|---|---|---|
| **Zoom-out jump at minimum (`0.25 → 1.0`)** | `viewer.ts` (`stepZoomScale`) | `0.25 - 0.25 = 0`; `clampZoomScale(0)` defaulted non-positive input to `VIEWER_DEFAULT_ZOOM` (`1.0`). | Clamped stepped result via `Math.max(VIEWER_MIN_ZOOM, next)` before `clampZoomScale()`. | `newspaper_viewer_and_search.test.mjs` (`41/41` → `65/65` L4 pass). |
| **ESLint `set-state-in-effect` warnings** | `useNewspaperPageContent.ts` | Synchronous `setImageState(EMPTY_IMAGE_STATE)` inside effect reset branch. | Derived empty/loading view state cleanly using `{ ownerKey, reloadKey }`. | `eslint` `0` errors, `0` warnings. |
| **Cross-publication Archive search returned 0 hits (S7)** | `search.ts` / `useNewspaperSearch.ts` / `NewspaperSearch.tsx` | `Archive` scope still forwarded active `publication_code` & `edition_code` (`lokmat`/`mumbai-city`), excluding `Sakal`/`pune`. | Added `archiveFilter: 'all' \| 'publication' \| 'edition'` defaulting to `'all'` (omits pub/edition params unless explicitly narrowed). | Live Chrome re-check: `GET /api/newspaper/search?q=सिंचन+अनुदान&fuzzy=false&limit=20&offset=0` → `1` hit → jumped directly to **Sakal / pune / 19 Dec 2026 / Page 10**! |
| **Local runner env mismatch (`502` on first browser boot)** | Scratch runner (`run_p5c_browser_stack.py`) | Set `BACKEND_INTERNAL_URL`, whereas `backendClient.ts` reads `BACKEND_URL` / `FASTAPI_BACKEND_URL`. | Updated scratch script to set `BACKEND_URL` and `FASTAPI_BACKEND_URL` (no repo edit). | Full live stack responded HTTP `200`. |

---

## 4. Browser Verification Summary (Google Chrome + Live PG16/FastAPI/Next.js)
- **Subagent used:** 1 authorized `browser` subagent (`Newspaper Viewer and Search Browser Verifier`; zero source edits, zero Git ops, zero nested subagents; `evaluate_script` was denied by user policy so measurements used network inspection, accessibility snapshots, and screenshots).
- **Scenarios:**
  - **S1 (Disabled mode):** Verified via existing unit guard (`newspaper_selection.test.mjs`); live stack ran with `NEXT_PUBLIC_NEWSPAPER_ENABLED=true`.
  - **S2 (Initial live reading):** **PASS** — dev pills/UUID cards removed; Page 1 `PORTRAIT 800×1200 px` + Marathi text + disclaimer rendered; **1** `/image` fetch (`reqid=120`).
  - **S3 & S12 (Page 10 realistic `3957×6319` image):** **PASS** — `10,593,104` bytes (~239 MiB estimated RGBA buffer), loaded cleanly (~2–3s), `PORTRAIT 3957×6319 px`, no mismatch badge, `समुद्री सेतू विस्तार प्रकल्प` displayed; Fit Width `17%`, Fit Page `6%`, Zoom Out disabled at min, Reset `100%` with internal scroll; **0** extra `/image` fetches during zoom/scroll.
  - **S4 (Independent availability & Spread):** **PASS** — P2 `SPREAD 1600×900 px` + `Native PDF Text`; P3 img + `Text Extraction Failed`; P4 img + `Text Extraction in Progress`; P5 `Page Image Not Yet Available` (**0** `/image` fetch) + text; P6 both unavailable (**0** `/image` fetch); P7 img + `Placeholder Text Hidden`.
  - **S5 (Zoom & Copy):** **PASS** — Fit Width `85%`, Fit Page `33%`, Reset `100%`, keyboard `+`/`-`/`0`, Copy → `Copied` + `aria-live` announcement, **0** extra `/image` fetches.
  - **S6 (Search):** **PARTIAL** — Exact Marathi (2 hits, highlight), `Mumbai` (1 hit), `₹५,४००` (1 hit), fuzzy `कोकन` (`fuzzy=true`, `Similar spelling`), and zero results (`No matching pages found.`) **PASS**; native Chromium `<input type="date">` spinbutton `>30d` test blocked by browser automation tool timeout (verified by unit test).
  - **S7 (Result navigation):** **PASS** for cross-page (Page 10) and cross-publication (**fixed & re-verified**: `Sakal / pune / 19 Dec 2026 / Page 10` with highlight and results kept visible); cross-date Archive input blocked by native date input automation (`15 Nov 2026` pill worked manually).
  - **S8 (Rapid interactions):** **PARTIAL PASS** — Settled cleanly on Page 1 with zero stale leaks and zero console errors.
  - **S9 (Authorization — Palghar Collector):** **PASS** — `No editions` for Lokmat; Archive `All Publications` search for `पुणे रिंग रोड` returned `0` hits (`reqid=112`, `reqid=113`).
  - **S10 (Responsive):** **PASS (module)** at `1440×900`, `1280×800`, `768×900`, `390×844` (pre-existing shell header overlaps `● LIVE` at `768`/`390` — outside scope).
  - **S11 (Accessibility & Marathi toggle):** **PASS** (minor cosmetic nit: Marathi Reset button label renders compact `मूळ` inside `1440×900` toolbar). `End`/`ArrowLeft`/`Home`/`ArrowRight` verified with visible focus ring.
- **Image headers verified live:**
  - Page 1 (`800×1200`): `x-image-width-px: 800`, `x-image-height-px: 1200`, `cache-control: private, no-store`, `etag: "4580d20b..."`.
  - Page 10 (`3957×6319`): `x-image-width-px: 3957`, `x-image-height-px: 6319`, `cache-control: private, no-store`, `etag: "9180ce14..."`.

---

## 5. Final Level 4 Regression Evidence (Post-Fix)

| Check | Exact Command | Result | Time / Exit |
|---|---|---|---|
| **L4 Node Suite (8 files, 15 suites)** | `node --experimental-strip-types --test tests/newspaper_viewer_and_search.test.mjs tests/newspaper_selection.test.mjs tests/newspaper_client_and_proxy.test.mjs tests/auth_redirect.test.mjs tests/jwt.test.mjs tests/nirdeshak_fallback_security.test.mjs tests/url_security.test.mjs tests/copilot.test.mjs` | **`65 passed, 0 failed, 0 skipped`** | `1.57s` / `RC=0` |
| **TypeScript** | `npx tsc --noEmit` | **`0` errors** | `25.93s` / `RC=0` |
| **ESLint (14 Phase 5C files)** | `npx eslint <14 Phase 5C files>` | **`0` errors, `0` warnings** | `34.56s` / `RC=0` |
| **Production Build** | `npm run build` (`next build --webpack`, process-local `NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, `NEWSPAPER_INTEGRATION_ENABLED=true`) | **`PASS` (`41/41` routes; pre-existing `jose` & `middleware` warnings only)** | `89.23s` / `RC=0` |

- Backend remained completely untouched; Phase 4E backend suite (`233 passed, 0 failed, 3 skipped`; isolated worker `33 passed`) stands preserved.

---

## 6. Feature Traceability & Phase 5D Clipping Handoff
- **Original requirements 1–11** trace directly across `NewspaperSelectionBar` → `NewspaperSearch` / `NewspaperSearchResults` → `NewspaperPageNavigation` → `NewspaperPageViewer` / `NewspaperTextPanel` → `client.ts` → `/api/newspaper/[...path]` → `/api/v1/newspaper/*`.
- **Phase 5D Handoff (`NewspaperClippingViewportState`):** `NewspaperPageViewer` exposes `editionId`, `pageId`, `physicalPageNumber`, `imageSha256`, `naturalWidthPx`, `naturalHeightPx`, `displayedWidthPx`, `displayedHeightPx`, `zoomScale`, `zoomMode`, `scrollLeft`, `scrollTop`, and `imageBoundingRect` via `onViewportChange` (no crop UI or storage added).
- **Remaining Risks / Deferrals:** Ordinary production login `maha_backend_token` issuance (platform team); `6250×10035` dense broadsheet (~239 MiB RGBA) and `7914×6319` real landscape spread browser memory testing; Marathi `0/24` GT accuracy validation; manual rectangular clipping (Phase 5D).

## 7. PowerShell Reproduction
```powershell
Set-Location "frontend\MCC"
node --experimental-strip-types --test tests/newspaper_viewer_and_search.test.mjs tests/newspaper_selection.test.mjs tests/newspaper_client_and_proxy.test.mjs
npx tsc --noEmit
$env:NEXT_PUBLIC_NEWSPAPER_ENABLED = "true"
$env:NEWSPAPER_INTEGRATION_ENABLED = "true"
npm run build
```
