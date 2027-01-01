# Project EUREKA — Phase 5B: Live Newspaper Selection, Edition Browsing & Dynamic Page Navigation

**Status:** `IMPLEMENTATION COMPLETE — PARTIAL VERIFICATION` *(all unit, mocked integration, live TCP HTTP + `selection.ts` driver, `tsc`, `eslint`, and production `next build` checks pass; interactive click-through browser UI automation and unified production login remain unverified)*\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Feature Flag Defaults:** `NEWSPAPER_PIPELINE_ENABLED=false` (backend), `NEWSPAPER_INTEGRATION_ENABLED=false` (proxy), `NEXT_PUBLIC_NEWSPAPER_ENABLED=false` (client bundle)\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-20\

---

## 1. Actual Modified & Created Files

Zero backend files, proxy files, shared auth files, `package.json`, `package-lock.json`, `tsconfig.json`, or legacy mock data were modified.

| File | Change | Responsibility |
|---|---|---|
| `frontend/MCC/src/lib/newspaper/selection.ts` | Added | Pure erasable-only TS selection state model, `newspaperSelectionReducer`, `sortPagesNumerically`, timezone-safe `formatDisplayDate`, `deriveRegionalEditions`, `deriveDatesForRegion`, `fetchAuthorizedEditionsPagewise` (`limit=100`, max `5` pages = `500` rows), `createRequestGuard`, `classifyNewspaperError`, and `buildPhase5CHandoff`. |
| `frontend/MCC/src/lib/newspaper/useNewspaperSelection.ts` | Added | `'use client'` hook coordinating `AbortController` cancellation per channel, React Strict Mode cleanup, publication/edition/date/detail flows, and targeted historical-date lookups without calling Phase 5C/5D endpoints. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperSelectionBar.tsx` | Added | Accessible bilingual (`mr`/`en`) publication selector, regional edition selector, native `YYYY-MM-DD` date input, quick available-date pills, truncation notice, and explicit refresh button. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperPageNavigation.tsx` | Added | Dynamic physical-page tab strip keyed by `page.page_id`, numeric ordering, `role="tablist"`/`role="tab"` + `ArrowLeft`/`ArrowRight`/`Home`/`End` keyboard navigation, optional `printed_page_number`, `supplement_label`, `is_double_page_spread`, and status indicators keeping `FAILED` pages selectable. |
| `frontend/MCC/src/components/portal/newspaper/NewspaperLiveBrowser.tsx` | Added | Live mode container rendering selection bar, distinct error/empty/loading panels, page navigation, and a minimal Phase 5C handoff metadata panel (no mock content, no image viewer, no OCR text panel, no search/upload/retry UI). |
| `frontend/MCC/src/components/portal/NewspaperScreen.tsx` | Modified (`+10/-1`) | Wraps untouched legacy screen as `LegacyNewspaperScreen` and gates `NewspaperLiveBrowser` strictly behind `isNewspaperClientEnabled()` so disabled builds preserve legacy behavior with zero live requests. |
| `frontend/MCC/tests/newspaper_selection.test.mjs` | Added | 9 executable L1/L2 tests covering numeric sorting, timezone-safe dates, region derivation, error classification, 12-page/page-10 UUID handoff, stale response rejection, cross-edition leakage guard, bounded pagination/truncation, and disabled/scope checks. |

---

## 2. Existing UI Component Reuse

- Reused unchanged: `MaterialIcon`, `Skeleton`, `useDashboardStore().language`, and MCC Tailwind card/tab/button tokens (`bg-white rounded-xl border border-slate-200`, `bg-slate-900 text-white` active tabs, `bg-slate-100 text-slate-700` inactive tabs).
- Legacy `NEWSPAPER_PUBLICATIONS`, broadsheet layout, clippings gallery, and clipping modal inside `LegacyNewspaperScreen` remain untouched when `NEXT_PUBLIC_NEWSPAPER_ENABLED !== 'true'`.

---

## 3. User Interaction Flow

1. Open `/newspaper` (evaluated against build-time `NEXT_PUBLIC_NEWSPAPER_ENABLED === 'true'`).
2. `listPublications()` loads active publications returned by the backend (never hardcoded).
3. Select a publication → resets incompatible region, date, edition, pages, and selected page immediately.
4. `fetchAuthorizedEditionsPagewise()` retrieves authorized editions (`limit=100`, up to `5` batches / `500` rows; sets `truncated` warning at cap).
5. Derive regional editions and available dates strictly from returned rows (never inferred from 36 districts).
6. Select a regional edition and/or explicit `YYYY-MM-DD` date (if not in cached batch, triggers targeted `listEditions({ publish_date })` lookup; unmatched dates stay verbatim with an honest empty state).
7. Exact match resolves `activeEditionId` → clears previous edition/pages immediately → parallel `getEditionDetails()` + `getProcessingStatus()` (`status` failure does not hide valid page inventory).
8. Dynamic page tabs render numerically (`1..12`), keyed by `page.page_id`, keeping `FAILED` pages selectable.
9. Clicking or arrow-navigating a tab updates `selectedPageId` and derives `NewspaperPageHandoff` with zero extra network calls per page click.

---

## 4. Selection State Model & Cancellation

- Single predictable `useReducer` state in `selection.ts` with atomic transitions and derived `regionalEditions`, `availableDates`, `selectedPublication`, `selectedEditionSummary`, `selectedPage`, and `handoff`.
- Per-channel `AbortController` (`publications`, `editions`, `date_lookup`, `detail`) + monotonic `createRequestGuard()` sequence IDs discard stale or aborted responses and clean up cleanly under React Strict Mode and unmount.
- No new state management libraries added.

---

## 5. Backend Field Mapping & Phase 5C Handoff Contract

| Handoff Field (`NewspaperPageHandoff`) | Backend Source | Notes |
|---|---|---|
| `publicationCode`, `publicationName` | `edition.publication_code`, `edition.publication_name` | Backend authoritative |
| `regionalEditionCode`, `publishDate` | `edition.edition_code`, `edition.publish_date` | Strict `YYYY-MM-DD`, zero TZ drift |
| `editionId`, `selectedPageId` | `edition.edition_id`, `page.page_id` | UUIDs; never equated to page number |
| `physicalPageNumber` | `page.physical_page_number` | Drives tab ordering (`1..N`) |
| `printedPageNumber`, `supplementLabel`, `isDoublePageSpread` | Optional page/edition metadata | `null` when absent (never fabricated) |
| `imageAvailable`, `ocrTextAvailable`, `imageSha256` | `page.*` | Exact availability & digest |
| `imageWidthPx`, `imageHeightPx` | `null` in Phase 5B | Obtained by Phase 5C from `X-Image-Width-Px`/`X-Image-Height-Px` headers on `GET .../image` |
| `pageStatus`, `editionStatus`, `imagesReadyPages` | `page.status`, `processingStatus` fallback to `edition.status` | `imagesReadyPages` is `null` if status call failed |
| `extractionMethod`, `ocrEngine`, `ocrModelVersion`, `isMock`, `accuracyVerified` | `page.*` | `accuracyVerified` stays `false` until human GT approval |

---

## 6. Request Lifecycle & Feature Flags

- **All 3 flags off (default):** Legacy mock screen renders; proxy returns `503 FEATURE_DISABLED`; backend omits `/api/v1/newspaper/*` (`404`).
- **Frontend on + proxy off:** Live browser calls fail visibly with `503 FEATURE_DISABLED` (`kind: 'disabled_proxy'`); zero mock fallback.
- **Frontend + proxy on + backend off:** Calls return `404` (`kind: 'not_found'`); zero mock fallback.
- **Frontend off + backend on:** Legacy mock screen renders; zero live requests sent.
- **All 3 flags on:** Live browsing active. Note `NEXT_PUBLIC_NEWSPAPER_ENABLED` is **inlined at build time** into client bundles (`next build`), whereas `NEWSPAPER_INTEGRATION_ENABLED` is read dynamically at request runtime by `route.ts`.

### Read-Only Security Finding on Existing Token Bridge (Unchanged Pending Approval)
- `frontend/MCC/src/lib/newspaper/proxy.ts` invokes `bridgeVerifiedOfficer()` whenever `process.env.FASTAPI_JWT_SECRET` is configured, without a separate `NODE_ENV !== 'production'` or explicit opt-in bridge flag.
- If `FASTAPI_JWT_SECRET` is set in production for another service, `/api/newspaper/*` would implicitly bridge verified `maha_auth_token` cookies/Bearer JWTs into 5-minute FastAPI JWTs (still enforcing strict role/district allowlists and rejecting unsigned `maha_auth_user`, `director_konkan`, and bare `"Mumbai"`).
- **Action needed from security/platform team:** approve either an explicit opt-in flag (`NEWSPAPER_ALLOW_DEV_TOKEN_BRIDGE=true`) or removal of the bridge once unified login issues `maha_backend_token`. `proxy.ts` was left untouched in Phase 5B.

---

## 7. Requirement Traceability Matrix

| User Operation | Component / Hook | Client Function | Backend Endpoint | Verification | Remaining Gap |
|---|---|---|---|---|---|
| Open screen (flag off) | `NewspaperScreen.tsx` | None | None | L2 static + L3 disabled `200`/`503` | Interactive browser check pending |
| Load publications | `useNewspaperSelection` / `NewspaperSelectionBar` | `listPublications()` | `GET /api/v1/newspaper/publications` | L3 live TCP | Interactive browser check pending |
| Load regional editions & dates | `useNewspaperSelection` / `NewspaperSelectionBar` | `fetchAuthorizedEditionsPagewise()` | `GET /api/v1/newspaper/editions` | L1/L2 mocked + L3 live TCP | Archive >500 rows uses explicit date lookup |
| Historical date lookup | `useNewspaperSelection` | `listEditions({ publish_date })` | `GET /api/v1/newspaper/editions` | L2 mocked + L3 live (`2026-11-01`, empty `2026-10-10`) | None for Phase 5B |
| Load 12-page inventory & status | `useNewspaperSelection` | `getEditionDetails()` + `getProcessingStatus()` | `GET .../editions/{id}` & `/status` | L2 mocked + L3 live TCP (`PARTIAL_FAILURE`) | None for Phase 5B |
| Dynamic numeric page tabs | `NewspaperPageNavigation` | Derived from `state.pages` | N/A (zero extra fetch) | L1/L2 mocked + L3 live page 10 UUID | Keyboard interaction untested in real browser |
| Phase 5C handoff metadata | `NewspaperLiveBrowser` | `buildPhase5CHandoff()` | N/A | L2 mocked + L3 live TCP | Image/OCR/search/clip deferred to 5C/5D |

---

## 8. Four-Level Verification & Browser Status

| Level | Command / Environment | Result | Runtime / Exit | Type |
|---|---|---|---|---|
| **L1/L2 (Phase 5A+5B)** | `node --experimental-strip-types --test tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs` | **`26 passed, 0 failed, 0 skipped`** (6 suites) | `2.47s` / `NODE_RC=0` | Real TS execution; **mocked upstream** |
| **L3 (live TCP + driver)** | `live_phase5b_smoke.py` (`postgres:16-alpine` `127.0.0.1:5433`, Uvicorn `64922`, `next dev --webpack` enabled `64923` & disabled `64924`) | **`LIVE_PHASE5B_SMOKE=PASS`** (`lokmat`/`sakal` synthetic, regions `mumbai-city`/`pune`, 12-page numeric order, page 10 real UUID `FAILED`/`PARTIAL_FAILURE`/`image_available: true`, historical `2026-11-01`, empty `2026-10-10`, `sakal` reset, `MH-07` `403`, `502` outage, `503` disabled, `/newspaper` `200` auth-gated shell) | `2m51s` / `SMOKE_5B_RC=0` | **Live TCP HTTP** (synthetic fixtures; not real *Sakal* OCR) |
| **L4 (targeted Node)** | 7-file suite (`newspaper_selection`, `newspaper_client_and_proxy`, `auth_redirect`, `jwt`, `nirdeshak_fallback_security`, `url_security`, `copilot`) | **`50 passed, 0 failed, 0 skipped`** (11 suites) | `0.86s` / `L4_NODE_RC=0` | Unit & contract tests |
| **L4 (TypeScript)** | `npx tsc --noEmit` | **0 errors** | `12.06s` / `L4_TSC_RC=0` | Static type check (separate) |
| **L4 (ESLint)** | Targeted `eslint` on 8 Phase 5B/5A files (incl. `NewspaperScreen.tsx`) | **0 errors, 0 warnings** | `20.43s` / `L4_ESLINT_RC=0` | Static lint (separate) |
| **L4 (Production Build)** | `npm run build` (`next build --webpack`, process-local `NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, `NEWSPAPER_INTEGRATION_ENABLED=true`) | **PASS** (`41/41` routes incl. `ƒ /api/newspaper/[...path]` and `○ /newspaper`; pre-existing unrelated warnings only: dual lockfiles, `middleware` deprecation, `jose` Edge Runtime warning in `jwt.js`) | `71.4s` / `L4_BUILD_RC=0` | Production bundle build (separate) |

- **Browser UI automation status:** **NOT EXECUTED** — single-agent policy prohibits spawning a browser subagent without explicit user approval, and neither `playwright` nor `puppeteer` is installed in `frontend/MCC/node_modules`.
- **Production login status:** **NOT VERIFIED** — tests used `create_access_token()` isolated test JWTs; ordinary browser login (`/api/auth/login`) does not yet issue `maha_backend_token`.

---

## 9. Troubleshooting Guidance

| Symptom | Likely Cause | Resolution |
|---|---|---|
| Legacy mock screen still appears after setting env | `NEXT_PUBLIC_NEWSPAPER_ENABLED` changed without restarting/rebuilding Next.js | Restart `next dev` or rebuild with `$env:NEXT_PUBLIC_NEWSPAPER_ENABLED="true"` |
| `503 FEATURE_DISABLED` (`disabled_proxy`) | `NEWSPAPER_INTEGRATION_ENABLED` is not `'true'` | Set `$env:NEWSPAPER_INTEGRATION_ENABLED="true"` at Next.js runtime |
| `404` on publications/editions (`disabled_backend`) | Backend `NEWSPAPER_PIPELINE_ENABLED` is `false` | Enable `NEWSPAPER_PIPELINE_ENABLED=true` on FastAPI |
| `401 BACKEND_AUTH_UNAVAILABLE` | Browser only has `maha_auth_token` cookie | Align platform login to issue `maha_backend_token` (or approved dev config) |
| "Showing recent 500 editions" amber note | More than 500 authorized editions exist for publication | Select exact calendar date in **Publish Date** input for targeted lookup |
| Date shows "No Matching Edition Found" | No authorized issue exists on that calendar date | Pick one of the returned **Available Dates** pills or verify district scope |

---

## 10. Local Reproduction Commands (PowerShell)

```powershell
# Targeted tests, type-check, lint, and production build (process-local flags; no .env file)
Push-Location frontend\MCC
node --experimental-strip-types --test tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs tests\auth_redirect.test.mjs tests\jwt.test.mjs tests\nirdeshak_fallback_security.test.mjs tests\url_security.test.mjs tests\copilot.test.mjs
npx tsc --noEmit
npx eslint src\lib\newspaper\selection.ts src\lib\newspaper\useNewspaperSelection.ts src\components\portal\newspaper\NewspaperSelectionBar.tsx src\components\portal\newspaper\NewspaperPageNavigation.tsx src\components\portal\newspaper\NewspaperLiveBrowser.tsx src\components\portal\NewspaperScreen.tsx tests\newspaper_selection.test.mjs tests\newspaper_client_and_proxy.test.mjs
$env:NEXT_PUBLIC_NEWSPAPER_ENABLED = "true"
$env:NEWSPAPER_INTEGRATION_ENABLED = "true"
npm run build
Pop-Location
```

---

## 11. Exact Phase 5C Integration Handoff

- **Entry point:** `NewspaperLiveBrowser.tsx` already produces `handoff: NewspaperPageHandoff | null` and renders the deferred placeholder card below `NewspaperPageNavigation`.
- **Ready Phase 5A client functions for Phase 5C:** `getPageImageUrl(editionId, pageId)` / `getPageImage(editionId, pageId)` (capture `X-Image-Width-Px` / `X-Image-Height-Px` + `ETag` for Phase 5D clipping), `getPageText(editionId, pageId)` (display `accuracy_verified: false` notice; hide mock output), and `searchContent({ q, fuzzy: false, edition_id?, ... })` (jump cleanly via `hit.edition_id` + `hit.page_id`, checking `has_more` and `AbortSignal`).
- **Pre-5C decisions to resolve with user/platform team:** (1) approve token-bridge opt-in guard or unified `maha_backend_token` login issuance, (2) authorize interactive browser verification (Playwright or browser subagent), (3) confirm full-page static image rendering vs zoom/pan behavior for Phase 5C.
