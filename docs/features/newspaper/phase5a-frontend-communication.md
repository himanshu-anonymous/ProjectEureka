# Project EUREKA — Phase 5A: Authenticated Frontend Proxy & Typed Newspaper API Client

**Status:** `COMPLETE WITHIN APPROVED SCOPE`\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Feature Flag Defaults:** `NEWSPAPER_INTEGRATION_ENABLED=false` (server proxy), `NEXT_PUBLIC_NEWSPAPER_ENABLED=false` (Phase 5B UI), `NEWSPAPER_PIPELINE_ENABLED=false` (backend router)\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (unchanged)\
**Date:** 2026-12-20\

---

## 1. Frontend Files & Responsibilities

All new files are isolated strictly inside `frontend/MCC/` Newspaper boundaries. Zero edits were made to `NewspaperScreen.tsx`, mock/clipping data, `backendClient.ts`, `jwt.ts`, shared auth/CORS, `package.json`, `package-lock.json`, `tsconfig.json`, or any backend file.

| File | Responsibility |
|---|---|
| `frontend/MCC/src/lib/newspaper/types.ts` | Exact Phase 4E TypeScript DTOs (zero `any`, erasable-only TS), canonical publication codes, query/upload parameter interfaces, `NewspaperPageImageResult`, and `NewspaperClientError`. |
| `frontend/MCC/src/lib/newspaper/config.ts` | Proxy prefix (`/api/newspaper`), upstream prefix (`/api/v1/newspaper`), upload size constants (`100 MiB` file / `101 MiB` multipart envelope), default-disabled flag helpers (`isNewspaperServerEnabled`, `isNewspaperClientEnabled`), and strict UUID / `YYYY-MM-DD` validators. |
| `frontend/MCC/src/lib/newspaper/client.ts` | Reusable typed client for all 11 operations plus token-free `getPageImageUrl()`, Unicode Marathi query preservation, explicit `false` serialization, `AbortSignal` + timeout handling, zero auto-retry on upload/retry mutations, and zero silent mock fallback. |
| `frontend/MCC/src/lib/newspaper/proxy.ts` | Dependency-injected, fail-closed server-side proxy core: explicit 11-route allowlist, query filtering, strict auth/role/district checks, same-origin CSRF enforcement on cookie `POST`, `redirect: 'error'`, streaming binary image forwarding, byte-capped streaming multipart forwarding (`TransformStream` + `duplex: 'half'`), error sanitization, and timeout/outage mapping. |
| `frontend/MCC/src/app/api/newspaper/[...path]/route.ts` | Thin Next.js 16 App Router Route Handler (`runtime = 'nodejs'`, `dynamic = 'force-dynamic'`, `maxDuration = 60`) wiring `getBackendEndpoint()`, `lookupDistrictMeta()`, `verifyAuthToken()`, and `jose.SignJWT` into `proxy.ts`. Placed at `/api/newspaper/*` to avoid colliding with `next.config.mjs` fallback rewrite `/api/v1/:path*`. |
| `frontend/MCC/tests/newspaper_client_and_proxy.test.mjs` | 17 executable L1/L2 tests using `node:test` + an isolated `typescript.transpileModule` temp loader (Node 20+ CI and Node 26 compatible without modifying `tsconfig.json`). |

---

## 2. Backend Endpoint-to-Client-Function Mapping & Traceability

| # | Product Operation | Client Function | Same-Origin Proxy Route | FastAPI Upstream Endpoint | Expected Success | Verification Evidence | Remaining Limitation |
|---:|---|---|---|---|---|---|---|
| 1 | List publications | `listPublications()` | `GET /api/newspaper/publications` | `GET /api/v1/newspaper/publications` | `200` `NewspaperPublicationDTO[]` | L1 mock + L3 live Next.js/FastAPI | None for Phase 5A |
| 2 | List editions | `listEditions(params)` | `GET /api/newspaper/editions` | `GET /api/v1/newspaper/editions` | `200` `NewspaperEditionSummaryDTO[]` | L1 mock + L3 live | District scope enforced server-side |
| 3 | Upload edition | `uploadEdition(input)` | `POST /api/newspaper/editions/upload` | `POST /api/v1/newspaper/editions/upload` | `202` created / `200` dup | L2 streamed cap + L3 live `202`/`200`/`409` | Max `100 MiB` file (`101 MiB` multipart) |
| 4 | Edition detail | `getEditionDetails(id)` | `GET /api/newspaper/editions/{edition_id}` | `GET /api/v1/newspaper/editions/{edition_id}` | `200` `NewspaperEditionDetailDTO` | L1 mock + L3 live | UI integration in Phase 5B |
| 5 | Processing status | `getProcessingStatus(id)` | `GET /api/newspaper/editions/{edition_id}/status` | `GET /api/v1/newspaper/editions/{edition_id}/status` | `200` `NewspaperProcessingStatusDTO` | L1 mock + L3 live | Polling UI deferred to Phase 5B |
| 6 | List edition pages | `listEditionPages(id, params)` | `GET /api/newspaper/editions/{edition_id}/pages` | `GET /api/v1/newspaper/editions/{edition_id}/pages` | `200` `NewspaperPageMetadataDTO[]` | L1 mock + L3 live | Dynamic tab UI deferred to Phase 5B |
| 7 | Page metadata | `getPageMetadata(edId, pageId)` | `GET /api/newspaper/editions/{edition_id}/pages/{page_id}` | `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}` | `200` `NewspaperPageMetadataDTO` | L1 mock + L3 live | Cross-edition mismatch returns `403`/`404` |
| 8 | Page image | `getPageImageUrl()` / `getPageImage()` | `GET /api/newspaper/editions/{edition_id}/pages/{page_id}/image` | `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/image` | `200` binary `image/*` | L2 byte/header + L3 live SHA-256 | Streamed as `chunked` (`Content-Length` omitted per RFC 9112) |
| 9 | Page OCR text | `getPageText(edId, pageId)` | `GET /api/newspaper/editions/{edition_id}/pages/{page_id}/text` | `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/text` | `200` `NewspaperPageTextDTO` | L1 mock + L3 live (populated + null) | `accuracy_verified` remains `false` |
| 10 | Content search | `searchContent(params)` | `GET /api/newspaper/search` | `GET /api/v1/newspaper/search` | `200` `NewspaperSearchResponseDTO` | L1/L2 Marathi + L3 live exact | `fuzzy=false` default; backend `7d`/`30d` IST bounds |
| 11 | Retry failed page | `retryFailedPage(edId, pageId)` | `POST /api/newspaper/editions/{edition_id}/pages/{page_id}/retry` | `POST /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/retry` | `202` `NewspaperPageRetryResponseDTO` | L2 CSRF + L3 live `202`/`409` | Admin-only pending DGIPR policy decision |

---

## 3. Feature Flag Configuration

| Flag | Scope | Default | Behavior When Off | Behavior When `'true'` |
|---|---|---|---|---|
| `NEWSPAPER_INTEGRATION_ENABLED` | Next.js server runtime (`route.ts`) | `false` (disabled) | Returns `503 FEATURE_DISABLED` without contacting FastAPI | Enables `/api/newspaper/*` allowlisted proxy |
| `NEXT_PUBLIC_NEWSPAPER_ENABLED` | Browser-visible (Phase 5B UI) | `false` (disabled) | Existing `NewspaperScreen.tsx` mock UI remains active | Future Phase 5B UI switches to live client calls |
| `NEWSPAPER_PIPELINE_ENABLED` | FastAPI backend | `false` (disabled) | `/api/v1/newspaper/*` routes are not mounted (`404`) | Mounts the 11 authenticated FastAPI routes |

- **Strictly opt-in:** Flags require the exact string `'true'`. Values such as `'1'`, `'yes'`, `'false'`, or unset keep integration disabled.
- **No persistent `.env` files created:** Pass flags via process environment during local testing.
- **Error policy when enabled:** Never fall back silently to mock data on API failure; surface `NewspaperClientError` directly in UI states.

---

## 4. Authenticated Image Retrieval & Upload Strategy

- **Same-origin binary image proxy:**
  - `getPageImageUrl(editionId, pageId)` emits `/api/newspaper/editions/{edition_id}/pages/{page_id}/image` with **zero tokens in URLs or query strings**.
  - Proxy streams `upstream.body` (`ReadableStream`) directly without Base64 encoding, JSON wrapping, or full-body buffering.
  - Preserved headers: `Content-Type`, `ETag` (quoted SHA-256), `X-Physical-Page-Number`, `X-Image-Width-Px`, `X-Image-Height-Px`. Enforced headers: `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
  - **Observed Next.js 16 framing behavior:** During live L3 verification, Node's HTTP server emitted `Transfer-Encoding: chunked` and omitted `Content-Length` (compliant with HTTP/1.1 RFC 9112 §6.1). `client.ts` types `contentLength: number | null` accordingly; exact byte count and SHA-256 were verified unchanged.
  - **Non-image defense:** Upstream `200` responses without `Content-Type: image/*` fail closed with `502 INVALID_IMAGE_RESPONSE`.
- **Bounded streaming multipart upload:**
  - Validates `Content-Type: multipart/form-data; boundary=...` (`400` otherwise) and declared `Content-Length <= 101 MiB` (`413` early).
  - Pipes `request.body` through a byte-counting `TransformStream` with `duplex: 'half'` so chunked uploads without `Content-Length` are still cut off at `413 PAYLOAD_TOO_LARGE`.
  - Live L3 verified `duplex: 'half'` streaming works end-to-end on Next.js 16.4.6 + Node 26.7.0 + FastAPI Uvicorn.
- **Platform authentication dependency (important handoff note):**
  - Existing `/api/auth/login` issues `maha_auth_token` (signed with frontend `JWT_SECRET`, MCC role slugs) but does **not** issue `maha_backend_token` (FastAPI `JWT_SECRET_KEY`, backend role enums).
  - Unlike `api/v1/copilot/[...path]/route.ts`, this proxy **never** defaults to `admin`, **never** trusts unsigned `maha_auth_user`, **never** hardcodes fallback JWT secrets, **never** escalates `director_konkan` to `DG State Admin`, and **never** calls `/api/v1/auth/token`.
  - Cookie-only browser requests using `maha_auth_token` require either unified platform issuance of `maha_backend_token` or explicit `FASTAPI_JWT_SECRET` configuration on the Next.js server; otherwise the proxy fails closed with `401 BACKEND_AUTH_UNAVAILABLE`.

---

## 5. Synthetic Request & Response Examples

- **Search request (`fuzzy=false` preserved, Marathi Unicode URL-encoded):**
  ```text
  GET /api/newspaper/search?q=%E0%A4%AE%E0%A4%B9%E0%A4%BE%E0%A4%B0%E0%A4%BE%E0%A4%B7%E0%A5%8D%E0%A4%9F%E0%A5%8D%E0%A4%B0&fuzzy=false
  ```
- **Synthetic `NewspaperSearchResponseDTO`:**
  ```json
  {
    "query_normalized": "महाराष्ट्र",
    "count": 1,
    "limit": 20,
    "offset": 0,
    "has_more": false,
    "fuzzy_applied": false,
    "effective_date_from": "2026-12-14",
    "effective_date_to": "2026-12-20",
    "hits": [
      {
        "publication_code": "lokmat",
        "publication_name": "Lokmat",
        "edition_id": "11111111-2222-4333-8444-555555555555",
        "edition_code": "mumbai-city",
        "publish_date": "2026-12-20",
        "page_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "physical_page_number": 1,
        "extraction_method": "PDF_TEXT",
        "ocr_engine": "pypdfium2",
        "ocr_model_version": "5.15.2",
        "is_mock": false,
        "engine_confidence_score": null,
        "accuracy_verified": false,
        "snippet": "महाराष्ट्र ...",
        "match_mode": "exact",
        "similarity_score": 1.0,
        "image_available": true
      }
    ]
  }
  ```
- **Synthetic error envelope (`NewspaperAPIErrorDTO`):**
  ```json
  {
    "error_code": "FEATURE_DISABLED",
    "message": "Newspaper frontend integration is disabled.",
    "http_status": 503
  }
  ```

---

## 6. Error Handling Contract

| HTTP Status | `error_code` | Meaning / Client Flag |
|---:|---|---|
| `400` | `TOKEN_IN_QUERY_FORBIDDEN` / `VALIDATION_ERROR` / `INVALID_IDENTIFIER` | Token passed in URL query string, invalid date/UUID, or bad multipart request |
| `401` | `UNAUTHORIZED` / `BACKEND_AUTH_UNAVAILABLE` | Missing/invalid session or backend bridge unset (`isAuthError = true`) |
| `403` | `FORBIDDEN` / `CSRF_ORIGIN_MISMATCH` | Out-of-scope district, `include_mock`, unapproved role (`director_konkan`), or cross-origin cookie `POST` (`isAuthError = true`) |
| `404` | `NOT_FOUND` / `ASSET_UNAVAILABLE` | Disallowed route, missing edition/page/image, or backend flag disabled |
| `405` | `METHOD_NOT_ALLOWED` | Disallowed HTTP method (`Allow` header returned) |
| `409` | `DUPLICATE_CONFLICT` / state conflict | Conflicting upload SHA-256 or invalid retry state (completed/active page) |
| `413` | `PAYLOAD_TOO_LARGE` | Upload exceeds `100 MiB` file / `101 MiB` multipart limit |
| `422` | `VALIDATION_ERROR` | FastAPI request schema validation failure |
| `502` | `UPSTREAM_UNAVAILABLE` / `INVALID_IMAGE_RESPONSE` | FastAPI unreachable or non-image body on image route (`isRetryable = true` on reads) |
| `503` | `FEATURE_DISABLED` / `SEARCH_TIMEOUT` | Server flag disabled or PostgreSQL `57014` statement timeout (`isFeatureDisabled` / `isTimeout`) |
| `504` | `UPSTREAM_TIMEOUT` | Proxy upstream deadline exceeded (`isTimeout = true`) |

Upstream error messages redact the backend origin (`[backend]`) and any `Bearer ...` substrings.

---

## 7. Requirement Traceability Summary

- **Canonical publication codes:** `lokmat`, `loksatta`, `maharashtratimes`, `sakal`, `lokmat_samachar` (Hindi sister edition kept separate). Backend aliases (`lokmat_marathi` -> `lokmat`, `maharashtra_times` -> `maharashtratimes`) verified live on upload.
- **Historical dates & archive window:** Client omits `date_from`/`date_to` unless supplied by caller, preserving backend `7`-day default / `30`-day max IST archive rules and explicit `edition_id` / `publish_date` historical bypass.
- **Image/OCR independence:** Verified live that page 2 (`status: FAILED`, `ocr_text: null`) serves its full PNG image (`200`, matching SHA-256) independently.
- **Deferred UI scope:** No edits to `NewspaperScreen.tsx`, no publication picker, no dynamic page tabs, no image viewer, no manual clipping UI in Phase 5A.

---

## 8. Four-Level Verification Evidence

| Level | Command / Environment | Result | Runtime / Exit | Evidence Type |
|---|---|---|---|---|
| **L1 — Unit & Contract** | `node --experimental-strip-types --test tests\newspaper_client_and_proxy.test.mjs` (inside `L4` below, also standalone) | Included in 17 Newspaper tests (`0` fail, `0` skip) | `1.33s` standalone / `RC=0` | Real TS module execution via `ts.transpileModule`; mocked `fetch` |
| **L2 — Proxy Integration** | Same suite (`Phase 5A L2` describe block) | 10/10 proxy cases (`503`, `401`, `404`, `405`, `400`, `403`, CSRF, PNG SHA-256, Marathi, `413`, `502`/`504`) | Included above / `RC=0` | Executable proxy core; **mocked upstream** |
| **L3 — Live Next.js + FastAPI + PG16** | `live_phase5a_smoke.py` (disposable `postgres:16-alpine` on `127.0.0.1:5433`, Uvicorn `127.0.0.1:58725`, `next dev --webpack` `127.0.0.1:58726` & disabled `58727`) | **`LIVE_PHASE5A_SMOKE=PASS`** (11/11 routes, streaming upload `202`/`200`/`409`, chunked PNG SHA-256 & headers, Marathi exact search, `403` district/CSRF, retry `202`/`409`, cookie image `GET`, disabled `503`) | `3m38s` / `SMOKE_RC=0` | **Live TCP HTTP** (synthetic `PDF_TEXT` fixture, not real OCR) |
| **L4 — Targeted Frontend Regression** | `node --experimental-strip-types --test tests\newspaper_client_and_proxy.test.mjs tests\auth_redirect.test.mjs tests\jwt.test.mjs tests\nirdeshak_fallback_security.test.mjs tests\url_security.test.mjs tests\copilot.test.mjs` | **`41 passed, 0 failed, 0 skipped`** (9 suites) | `1.9s` / `L4_NODE_RC=0` | Unit & contract tests |
| **L4 — TypeScript Check** | `npx tsc --noEmit` (`frontend/MCC`) | **0 errors** | `63.87s` / `L4_TSC_RC=0` | Static type check (separate from test counts) |
| **L4 — Targeted ESLint** | `npx eslint src\lib\newspaper\*.ts "src\app\api\newspaper\[...path]\route.ts" tests\newspaper_client_and_proxy.test.mjs` | **0 errors, 0 warnings** | `35.86s` / `L4_ESLINT_RC=0` | Static lint (separate from test counts) |

- Backend files were **unchanged** in Phase 5A; Phase 4E backend verification (`233 passed, 0 failed, 3 skipped` + `33 passed` isolated worker venv) remains valid without rerunning.
- Full MCC production build (`next build`) was deliberately omitted in Phase 5A and remains scheduled for Phase 5B/final frontend acceptance.

---

## 9. Troubleshooting Guidance

| Symptom | Likely Cause | Check / Resolution |
|---|---|---|
| Proxy returns `503 FEATURE_DISABLED` | `NEWSPAPER_INTEGRATION_ENABLED` is not `'true'` | Set `$env:NEWSPAPER_INTEGRATION_ENABLED="true"` before starting Next.js |
| Backend returns `404` on `/api/v1/newspaper/*` | Backend `NEWSPAPER_PIPELINE_ENABLED` is `false` | Enable `NEWSPAPER_PIPELINE_ENABLED=true` on FastAPI |
| Proxy returns `401 BACKEND_AUTH_UNAVAILABLE` | Only `maha_auth_token` cookie exists and `FASTAPI_JWT_SECRET` is unset | Provide `maha_backend_token` cookie or set `FASTAPI_JWT_SECRET` matching FastAPI `JWT_SECRET_KEY` (never hardcode) |
| Proxy returns `401 UNAUTHORIZED` | Missing/expired session token | Re-authenticate; never pass token in URL query string |
| Proxy returns `403 CSRF_ORIGIN_MISMATCH` | Cookie-authenticated `POST` missing or mismatched `Origin`/`Referer` | Issue `POST` from same origin matching `Host` / `X-Forwarded-Host` |
| Proxy returns `403 FORBIDDEN` | Out-of-scope district, `director_konkan`, `include_mock`, or non-admin upload/retry | Check user role/district claim (`MH-01..MH-36`; bare `"Mumbai"` is rejected) |
| Newspaper list is empty | DB has no seeded/ingested editions or district scope filters all rows | Upload an edition or check `GET /api/newspaper/editions` filters |
| Image fails to load | Missing rendered PNG, `401`/`403`, or non-image upstream response (`502`) | Inspect `GET .../pages/{page_id}` `image_available` and proxy status code |
| OCR text is unavailable | Page is `PENDING`/`QUEUED`/`PROCESSING`/`FAILED` or `is_mock` hidden | Image remains readable; inspect `status` and `error_summary` |
| Search returns `503 SEARCH_TIMEOUT` | Query exceeded PG `5000ms` statement timeout | Narrow date range or keep `fuzzy=false` |
| Upload returns `413 PAYLOAD_TOO_LARGE` | File > `100 MiB` or multipart payload > `101 MiB` | Reduce PDF/ZIP size below configured cap |
| Proxy returns `502 UPSTREAM_UNAVAILABLE` | FastAPI unreachable or wrong `BACKEND_URL` | Verify `BACKEND_URL` / `FASTAPI_BACKEND_URL` points to running FastAPI |
| Environment flags inconsistent | Client flag `'true'` while server/backend flag `'false'` | Align all three flags during local activation |

---

## 10. Local Reproduction Commands (PowerShell)

```powershell
# Targeted Phase 5A + auth/proxy regression, type-check, and lint
Push-Location frontend\MCC
node --experimental-strip-types --test tests\newspaper_client_and_proxy.test.mjs tests\auth_redirect.test.mjs tests\jwt.test.mjs tests\nirdeshak_fallback_security.test.mjs tests\url_security.test.mjs tests\copilot.test.mjs
npx tsc --noEmit
npx eslint src\lib\newspaper\types.ts src\lib\newspaper\config.ts src\lib\newspaper\client.ts src\lib\newspaper\proxy.ts "src\app\api\newspaper\[...path]\route.ts" tests\newspaper_client_and_proxy.test.mjs
Pop-Location

# Local activation environment variables (process-local; do not commit .env files)
$env:NEWSPAPER_INTEGRATION_ENABLED = "true"
$env:NEXT_PUBLIC_NEWSPAPER_ENABLED = "true"
$env:BACKEND_URL = "http://127.0.0.1:8000"
```

---

## 11. Exact Phase 5B Integration Handoff

- **Reusable imports ready for `NewspaperScreen.tsx`:** `listPublications`, `listEditions`, `getEditionDetails`, `listEditionPages`, `getPageMetadata`, `getPageImageUrl`, `getPageImage`, `getPageText`, `searchContent`, `uploadEdition`, `getProcessingStatus`, `retryFailedPage` from `@/lib/newspaper/client`, plus `isNewspaperClientEnabled()` from `@/lib/newspaper/config` and DTO types from `@/lib/newspaper/types`.
- **Mock fields to replace in `NewspaperScreen.tsx` (currently untouched):**
  - Hardcoded `NEWSPAPER_PUBLICATIONS` (`id`, `name`, `editionName`, `dateStrEn`, `pages[]`) -> `listPublications()` + `listEditions()` + `getEditionDetails()` / `listEditionPages()`.
  - Mock `ocrTextMr` / `ocrTextEn` articles -> `getPageText()` canonical `ocr_text` (displaying `accuracy_verified: false` notice; never presenting mock content as live OCR).
  - Static article cards -> static rendered image via `getPageImageUrl()` (plus `X-Image-Width-Px`/`X-Image-Height-Px` via `getPageImage()` for Phase 5 manual clipping coordinate mapping).
- **Recommended Phase 5B sequence:** (1) Gate live path behind `isNewspaperClientEnabled()` (retaining mock UI when disabled), (2) resolve unified login issuance of `maha_backend_token` (or explicit `FASTAPI_JWT_SECRET` dev config) with platform team, (3) wire publication -> edition -> date -> dynamic page tabs -> selected page image -> OCR text, (4) wire exact-first Marathi search (`fuzzy` toggle opt-in, `has_more`, `AbortSignal`), (5) wire optional admin upload/status/retry and locked V1 manual clipping UI, (6) run full `next build` acceptance.
