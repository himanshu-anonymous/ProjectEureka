# Project EUREKA — Phase 5B.1: Frontend Corrections, Authentication Isolation & Browser Verification

**Status:** `COMPLETE WITHIN APPROVED SCOPE` *(all authorized Newspaper-feature corrections, auth-bridge isolation Matrix A–L, image-dimension source proof, edition/128-page inventory verification, interactive Chrome 159 verification including Bug 1 & Bug 2 re-checks, L4 regression, `tsc`, `eslint`, and production `next build` pass; ordinary production login backend-token issuance remains an external platform dependency)*\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-20\

---

## 1. Confirmed Phase 5B Gaps & Corrections

| Issue | Observed Before | Root Cause | Fix Applied | Verification |
|---|---|---|---|---|
| **Auth bridge activation (`proxy.ts`)** | `FASTAPI_JWT_SECRET` alone activated `bridgeVerifiedOfficer()`, even in production | Missing opt-in flag & environment gate | Added server-only `isNewspaperDevAuthBridgeAllowed()` requiring `NODE_ENV === 'development' && NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED === 'true'` (`config.ts`, `proxy.ts`, `route.ts`) | Matrix A–L in `newspaper_client_and_proxy.test.mjs` |
| **Bug 1: Empty-date infinite loop (S6, P0/P1)** | `54x` repeated `GET /api/newspaper/editions?...publish_date=2026-10-10` calls | `mergeEditionsUnique(state.editions, [])` returned a new array ref inside an effect depending on `state.editions` | Preserved `state.editions` ref when `matches.length === 0` + tracked `lastDateLookupKey` (`selection.ts`, `useNewspaperSelection.ts`) | Chrome 159 re-check: **1** request per empty date + unit test |
| **Bug 2: Stuck skeleton on fast date typing (S3, P1)** | Rapid `20122026` typing triggered `ERR_ABORTED` leaving skeleton stuck & `Refresh` disabled | `selectPublishDate()` manually called `detailAbortRef.current?.abort()` even when `activeEditionId` stayed unchanged | Removed premature manual `.abort()` / `.invalidate('detail')` from callbacks; relied strictly on `useEffect` cleanups (`useNewspaperSelection.ts`) | Chrome 159 re-check: **0** stuck skeletons, **0** `ERR_ABORTED` + unit test |
| **Truncated historical discovery** | When `editionsTruncated === true`, targeted date lookup still filtered by `edition_code` | Could miss regions outside the initial 500-row batch | Omitted `edition_code` on targeted date lookup when `editionsTruncated === true` (`useNewspaperSelection.ts`) | Code + neutral truncated message in `NewspaperLiveBrowser.tsx` |
| **Neutral `404` error wording** | Generic `404` copy did not note backend flag ambiguity | Unmounted FastAPI router and missing resource both return `404` | Updated `classifyNewspaperError()` to neutral wording (`resource or endpoint`) | Unit test in `newspaper_selection.test.mjs` |
| **UI / A11y polish (4 browser catches)** | Wrapped `LIVE BROWSE (5B)` pill; 2-row toolbar at `1440px`; `<label for>` targeting `<Skeleton>` divs; per-keystroke date queries | Styling + conditional skeleton markup + un-debounced input | `whitespace-nowrap shrink-0`, `lg:flex-nowrap items-end`, conditional `<span>` label while loading + `name` attrs, `250ms` debounce, `scrollIntoView` on tab focus | Chrome 159 visually verified; `0` `<label for>` warnings |

---

## 2. Authentication Bridge Isolation & Test Matrix

- **New server-only configuration (never `NEXT_PUBLIC_*`):**
  - `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=false` (default disabled; strictly `=== 'true'` AND `NODE_ENV === 'development'`).
- **Behavior Matrix (Verified in `newspaper_client_and_proxy.test.mjs`):**
  - **A/B.** `NODE_ENV=production` + secret set + bridge flag absent or `'true'` → **`false`** (`401 BACKEND_AUTH_UNAVAILABLE`, zero bridging).
  - **C.** `NODE_ENV=development` + secret set + bridge flag absent/`'false'` → **`false`** (`401`).
  - **Unknown/non-dev `NODE_ENV`** (`undefined`, `'staging'`, `'test'`) + bridge flag `'true'` → **`false`**.
  - **D.** Dev + bridge `'true'` + missing secret → **`401 BACKEND_AUTH_UNAVAILABLE`**.
  - **E.** Dev + bridge `'true'` + approved synthetic principal + secret → existing strict role/district bridge allowed.
  - **F.** Existing `maha_backend_token` cookie → supported even when dev bridge is OFF.
  - **G–J.** Invalid frontend cookie (`401`), `director_konkan` (`403`), bare `"Mumbai"` (`403`), unsigned `maha_auth_user` (`401`) → all denied.
  - **K.** Invalid `Authorization: Bearer` header → forwarded verbatim to FastAPI `get_current_user` (`401`), zero privileged fallback.
  - **L.** Cross-origin cookie `POST` → `403 CSRF_ORIGIN_MISMATCH`.
- **External platform dependency:** Ordinary production MCC login (`/api/auth/login`) still issues only `maha_auth_token`, not `maha_backend_token`. The dev bridge is **not** production authentication.

---

## 3. Image Dimension Source-of-Truth Mapping

| Metadata Field | Backend Source | Frontend Type | Handoff Field (`NewspaperPageHandoff`) | Available When | Verification |
|---|---|---|---|---|---|
| `imageAvailable` | `NewspaperPageMetadataDTO.image_available` | `boolean` | `imageAvailable` | Page metadata load (5B) | L1/L2 + Chrome S4 |
| `imageSha256` | `NewspaperPageMetadataDTO.image_sha256` | `string \| null` | `imageSha256` | Page metadata load (5B) | L1/L2 + Chrome S4 |
| `isDoublePageSpread` | `NewspaperPageMetadataDTO.is_double_page_spread` | `boolean \| null` | `isDoublePageSpread` | Edition metadata (5B) | L1/L2 unit |
| `imageWidthPx` | `X-Image-Width-Px` header (`api_router.py:387`, PNG only) | `number \| null` | `imageWidthPx` | Image fetch (5C) — `null` in 5B | Phase 5A L3 + 5B.1 helper test |
| `imageHeightPx` | `X-Image-Height-Px` header (`api_router.py:389`, PNG only) | `number \| null` | `imageHeightPx` | Image fetch (5C) — `null` in 5B | Phase 5A L3 + 5B.1 helper test |
| `imageOrientation` | Derived client-side strictly from positive `(width, height)` | `'portrait' \| 'landscape' \| 'square' \| null` | `imageOrientation` | After `applyImageMetadataToHandoff()` (5C) | L1/L2 portrait/landscape/square/null tests |

- Confirmed read-only across `models.py`, `api_contracts.py`, `api_service.py`, and `api_router.py`: `NewspaperPageMetadataDTO` omits width/height; Phase 5B does not eagerly download images just to populate them.

---

## 4. Edition Discovery & 128-Page Inventory

- Initial discovery uses bounded `limit=100 × 5 = 500` rows with explicit `truncated` notice when capped (`<100`, `=100`, `>100`, `>500` verified in `newspaper_selection.test.mjs`).
- Targeted historical-date lookups omit `edition_code` when `editionsTruncated === true` so regions outside the initial 500 rows remain discoverable.
- Dynamic page tabs verified with metadata-only fixtures for **`1`, `12`, `100`, `101`, and `128` pages** (numeric order, exact UUID selection including page `128`, `FAILED` pages selectable, keyboard focus calls `scrollIntoView`).
- **Remaining limitation:** Discovering every possible region across archives >500 editions without selecting a date would require a future distinct-regions backend endpoint (not requested/modified in Phase 5B.1).

---

## 5. Interactive Browser Verification Outcomes (Google Chrome 159)

- **Subagent used:** 1 authorized `browser` subagent (`Newspaper Browser Verifier`, zero source edits, zero nested subagents).
- **Auth setup:** Built-in `Ctrl+Shift+D` Developer Persona Drawer (`State DG Observer` for S2–S6/S8–S9; `District Collector (Palghar)` for S7) on isolated local stack (`NODE_ENV=development`, `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=true`, ephemeral secret — **not** ordinary production login).
- **Scenarios:**
  - **S2 (Publications):** **PASS** (`Lokmat`, `Sakal (Synthetic)`, `LIVE BROWSE (5B)` pill, no `Clippings Gallery (516)` in module).
  - **S3 (Region & Date):** **PASS after Bug 2 fix** (`mumbai-city`/`pune`, `2026-12-20`, historical `2026-11-01`, `0` stuck skeletons, `0` `ERR_ABORTED`; non-blocking CDP note: unpaused 8-digit burst into native Chromium `<input type="date">` spinbuttons stayed on `2026-12-20` cleanly while segment typing and date chips worked reliably).
  - **S4 (Dynamic 12-Page Tabs):** **PASS** (tabs `1`–`12`, click tab `10` → `aria-selected="true"`, `FAILED`, `PARTIAL_FAILURE`, `Image: Available`, `Text: Unavailable`, `On image load (5C headers)`, `Verified: false`).
  - **S5 (Rapid Switches):** **PASS** (`lokmat` → `sakal` cleared stale IDs; `lokmat`/`pune` showed `PROCESSING`).
  - **S6 (Empty Date):** **PASS after Bug 1 fix** (`2026-10-10`, `2026-12-10`, `2026-12-01`, `2026-01-11` each sent **1** request, zero looping).
  - **S7 (Restricted Persona — Palghar Collector):** **PASS** (`No editions`, zero Mumbai/Pune leakage, zero looping).
  - **S8 (Accessibility & Language):** **PASS** (`ArrowRight`, `ArrowLeft`, `Home`, `End` worked; Marathi toggle translated Newspaper controls cleanly; **0** requests to `/image`, `/text`, `/search`, `/upload`, `/retry`).
  - **S9 (Responsive Layout):** **PASS for Newspaper module** at `1440x900` and `768x900` (minor narrow-desktop ~1280px trailing char wrap on UUID cards noted).
- **Pre-existing unrelated shell/login defects logged (NOT modified):** `/login` hydration mismatch with active cookie, `JanParichay SSO` tab auto-login as `director_konkan`, `/login` footer copyright clipping, shared shell breadcrumb `Newspaper Clippings (516 Daily)`, shell `768px` right-edge clipping & floating `NIRDESHAK` overlap, shell form fields missing `id`/`name`, and Palghar Collector overview bar showing `Kishor Gangurde`.

---

## 6. Four-Level Verification Evidence

| Level | Exact Run | Result | Runtime / Exit | Type |
|---|---|---|---|---|
| **L1/L2 (Phase 5A+5B+5B.1)** | `node --experimental-strip-types --test tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs` | **`29 passed, 0 failed, 0 skipped`** (pre-Bug1/2 run); final combined run below includes all 32 Newspaper tests | `4.43s` / `NODE_RC=0` | Real TS execution; **mocked upstream** |
| **L3 (Interactive Chrome 159)** | `run_p5b1_browser_stack.py` (PG16 `5433`, FastAPI `18055`, Next.js dev `13055`) + 1 `browser` subagent | **S2–S9 PASS** after Bug 1 & Bug 2 fixes + re-verification (`1` req/empty date, `0` stuck skeletons, `0` forbidden endpoints, `0` JS errors on `/newspaper`) | Stack cleaned (`P5B1_STACK_CLEANED=true`) | **Real interactive browser** (dev bridge + synthetic fixtures) |
| **L4 (Targeted Node)** | 7-file suite (`newspaper_selection`, `newspaper_client_and_proxy`, `auth_redirect`, `jwt`, `nirdeshak_fallback_security`, `url_security`, `copilot`) | **`54 passed, 0 failed, 0 skipped`** (11 suites) | `1.47s` / `L4_NODE_RC=0` | Unit & contract tests |
| **L4 (TypeScript)** | `npx tsc --noEmit` | **0 errors** | `42.42s` / `L4_TSC_RC=0` | Static type check (separate) |
| **L4 (ESLint)** | Targeted `eslint` on 11 modified/added Phase 5B.1/5A files (incl. `NewspaperScreen.tsx`) | **0 errors, 0 warnings** | `31.2s` / `L4_ESLINT_RC=0` | Static lint (separate) |
| **L4 (Production Build)** | `npm run build` (`next build --webpack`, process-local `NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, `NEWSPAPER_INTEGRATION_ENABLED=true`) | **PASS** (`41/41` routes incl. `ƒ /api/newspaper/[...path]` and `○ /newspaper`; pre-existing unrelated warnings only) | `104.83s` / `L4_BUILD_RC=0` | Production bundle build (separate) |

- Backend files remained untouched; Phase 4E backend evidence stands preserved.

---

## 7. PowerShell Reproduction & Phase 5C Readiness

```powershell
Push-Location frontend\MCC
node --experimental-strip-types --test tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs tests\auth_redirect.test.mjs tests\jwt.test.mjs tests\nirdeshak_fallback_security.test.mjs tests\url_security.test.mjs tests\copilot.test.mjs
npx tsc --noEmit
npx eslint src\lib\newspaper\config.ts src\lib\newspaper\proxy.ts "src\app\api\newspaper\[...path]\route.ts" src\lib\newspaper\selection.ts src\lib\newspaper\useNewspaperSelection.ts src\components\portal\newspaper\NewspaperSelectionBar.tsx src\components\portal\newspaper\NewspaperPageNavigation.tsx src\components\portal\newspaper\NewspaperLiveBrowser.tsx src\components\portal\NewspaperScreen.tsx tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs
$env:NEXT_PUBLIC_NEWSPAPER_ENABLED = "true"
$env:NEWSPAPER_INTEGRATION_ENABLED = "true"
npm run build
Pop-Location
```

- **Phase 5C ready entry points:** `NewspaperLiveBrowser.tsx` (`handoff: NewspaperPageHandoff`), `applyImageMetadataToHandoff()` & `deriveImageOrientation()` from `selection.ts`, plus `getPageImageUrl()`, `getPageImage()`, `getPageText()`, and `searchContent({ q, fuzzy: false })` from `client.ts`.
- **Outstanding external / deferred items:** Unified platform login issuing `maha_backend_token` (external team), unrelated shell/login fixes listed in Section 5 (external team), optional distinct-regions endpoint for >500-edition archives (deferred), and Phase 5C/5D viewer, OCR text, search, and manual clipping UI.
