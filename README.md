# Maharashtra Command Center (DGIPR) — Frontend Repository

**Autonomous Narrative Governance, Public Communication & Media Intelligence Dashboard** for the **Directorate General of Information and Public Relations (DGIPR), Government of Maharashtra**.

> **Repository Scope:** This repository contains the **standalone, frontend-only Next.js application** (App Router UI + pluggable Next.js Route Handler BFF layer). All Python backend files, Docker configurations, database scripts, and duplicate mirrors have been removed, while every frontend screen and API handler is wired so connecting a new backend via `BACKEND_URL` or `NEXT_PUBLIC_API_BASE_URL` updates the live UI immediately.

---

## A. Project Overview

The Maharashtra Command Center provides real-time operational visibility and governance workflows across all **36 administrative districts** and **6 revenue divisions** of Maharashtra, supporting bilingual **English / Marathi (`en` / `mr`)** rendering across executive, district, and media views.

### Key Capabilities
- **Executive Three-Column Command Dashboard (`/`, `/dashboard`)**: Composite KPI ribbon (`avgTAT`, `totalReleases`, `sentimentIndex`, `misinformationTickets`), 4-pillar index (`Volume`, `TAT Speed`, `Sentiment`, `Crisis SLA`), Sentiment Assessment donut chart, interactive Maharashtra GIS district choropleth, live `/api/v1/ticker` breaking wire, `/api/news` Omni-Channel Live News Queue, and live alerts.
- **District & Division Operations (`/districts`, `/konkan-index`)**: Top/lower district benchmarking matrix, score decomposition charts, division filtering, and Konkan rapid-response index tracking.
- **Crisis War Room & Fact-Check (`/crisis`, `/fact-check`)**: 90-minute SLA rumor triage, rebuttal authorization workflow (`authorize`, `issue_advisory`, `request_edits`), and role-based clearance enforcement (`dg_admin`, `director_konkan`, `collector`, `dio_desk`).
- **Media, Print & Live Broadcasts (`/newspaper`, `/live-news`, `/live-events`, `/media`, `/media-intelligence`)**: Downloadable print clippings archive, TV broadcast relays, SSE Marathi/English audio-to-text stream (`LiveAudioTranscriptionPanel` on `/live-events`), and OCR ingestion.
- **Publications, Press Releases & Outdoor Hoardings (`/press-releases`, `/publications`, `/advertisements`, `/activities`)**: 5-language Lokrajya archive modal viewer, campaign creatives, and GIS hoardings synced with `/api/v1/hoardings`.
- **Biometric Roster & WebAuthn Passkeys (`/attendance`, `/profile`, `/settings`, `/login`)**: Position-segregated DIO/KRA biometric attendance ledger and hardware WebAuthn passkey registration/sign-in wired to `/api/v1/auth/webauthn/*`.
- **System Telemetry & Pipeline Flows (`/command-center`, `/system-monitoring`)**: Operational pipeline topology and raw ingestion inspection views.
- **Nirdeshak AI Copilot (`CopilotDrawer`)**: Streaming Server-Sent Events (SSE) assistant rendering KPI cards, tables, and ECharts visualizations via `OpenUILibrary`.

### Main Frontend Technologies
- **Framework**: Next.js `16.4.1` (App Router, Webpack dev/build)
- **UI Library**: React `19.3.1`, TypeScript `5`
- **Styling**: Tailwind CSS `3.4.1`, custom CSS keyframes & GIGW tokens (`src/app/globals.css`)
- **State Management**: Zustand `5.0.15` (`src/stores/dashboardStore.ts`)
- **Charts & Maps**: Apache ECharts `6.1.0` (`echarts-for-react` `3.0.6`), generated SVG GIS cartography (`src/data/maharashtraGeo.generated.ts`)
- **Icons**: `lucide-react` `1.60.0`, `@heroicons/react` `2.2.0`
- **Auth & Security**: `jose` `6.2.12` (12h HS256 JWT session cookies + upstream HS256 token minting), W3C WebAuthn browser helper (`src/lib/webauthnClient.ts`), URL scheme sanitizer (`src/lib/urlSecurity.ts`)
- **Tooling & Testing**: ESLint `9` (`eslint-config-next` `16.4.1`), Node.js test runner (`node --test`)

---

## B. Frontend Architecture

- **`src/app/`**: Next.js App Router pages, route `loading.tsx` skeleton boundaries, global CSS tokens, source detail inspector (`sources/[type]/[id]/page.tsx`), and pluggable BFF API Route Handlers (`api/*` & `api/v1/*`).
- **`src/middleware.ts`**: Redirects active authenticated sessions away from `/login` cleanly.
- **`src/services/`**: Single centralized API layer:
  - [`src/services/endpoints.ts`](src/services/endpoints.ts): Canonical `API_ENDPOINTS`, `BACKEND_ENDPOINTS`, `getPublicApiBaseUrl()`, `buildPublicApiUrl()`, `getBackendBaseUrl()`, `hasConfiguredBackendUrl()`, and `getBackendEndpoint()`.
  - [`src/services/apiClient.ts`](src/services/apiClient.ts): Shared `apiRequest<T>()`, `apiFetchRaw()`, `getJson()`, `postJson()`, `deleteJson()`, timeouts, Bearer auth header injection, and `ApiClientError`.
  - [`src/services/index.ts`](src/services/index.ts): Domain clients (`authService`, `dashboardService`, `crisisService`, `copilotService`, `mediaService`, `webauthnService`, `newsService`, `reportsService`).
- **`src/lib/backendAuth.ts` & `src/lib/backendClient.ts`**: Server-side upstream token minting/forwarding (`resolveBackendToken`), self-loop & serverless guards (`shouldAttemptBackendRequest`), transparent custom-backend proxy (`tryProxyToConfiguredBackend`), and schema adapters translating upstream `/api/v1/*` telemetry into strict frontend types with zero-crash fallback fixtures (`src/lib/serverData.ts`).
- **`src/stores/dashboardStore.ts`**: Global Zustand state store managing officer auth rehydration, EN/MR localization, division/district scoping, live API hydration, and crisis actions.
- **`src/components/`**: Modular feature components (`commandCenter/`, `copilot/`, `dashboard/`, `layout/`, `leadership/`, `notFound/`, `portal/`, `shared/`, `skeletons/`, `zones/`).
- **`src/data/` & `public/`**: Generated GIS paths (`maharashtraGeo.generated.ts`), district rosters, print clippings, hoarding imagery, videos, and icons.

---

## C. Final Directory Structure

```text
.
├── .github/
│   └── workflows/
│       ├── frontend-lint-typecheck.yml # CI: parallel ESLint + TypeScript typecheck
│       ├── frontend-test.yml           # CI: geo build & Node unit/API test suite (88 tests)
│       ├── frontend-build.yml          # CI: Next.js production webpack bundle build
│       └── frontend-smoke.yml          # CI: live mock-backend proxy & standalone runtime smoke check
├── public/
│   ├── hoardings/                     # Verified scheme hoarding SVGs & campaign assets
│   ├── videos/                        # Local video media assets
│   ├── favicon.svg
│   ├── icon.svg
│   └── MAHAGOV_ICON.svg
├── scripts/
│   ├── build-maharashtra-geo.mjs      # Generates src/data/maharashtraGeo.generated.ts
│   ├── generate-hoardings.mjs         # Generates scheme hoarding billboard SVG assets
│   └── verify-frontend-runtime.mjs    # Runtime smoke suite (pluggable backend proxy + UI routes)
├── src/
│   ├── middleware.ts                  # Authenticated /login redirect guard
│   ├── app/
│   │   ├── globals.css
│   │   ├── layout.tsx
│   │   ├── loading.tsx
│   │   ├── not-found.tsx
│   │   ├── page.tsx
│   │   ├── login/, dashboard/, districts/, crisis/, newspaper/
│   │   ├── live-news/, live-events/, media/, media-intelligence/
│   │   ├── press-releases/, publications/, advertisements/, activities/
│   │   ├── attendance/, fact-check/, konkan-index/, reports/
│   │   ├── notifications/, profile/, settings/
│   │   ├── command-center/{,pipeline-flow,raw-ingestion}/
│   │   ├── system-monitoring/{,pipeline-flow,raw-ingestion}/
│   │   ├── sources/[type]/[id]/
│   │   └── api/
│   │       ├── auth/{login,logout,me}/
│   │       ├── crisis/incidents/{, [id]/action}/
│   │       ├── dashboard/overview/
│   │       ├── departments/daily-report/
│   │       ├── districts/{, points-lost}/
│   │       ├── news/
│   │       ├── ocr/stream/
│   │       └── v1/{auth/webauthn/[...action],copilot/[...path],districts/[code]/[section],hoardings,sources/[type]/[id],ticker,transcription/stream}/
│   ├── components/
│   ├── data/
│   ├── lib/
│   │   ├── backendAuth.ts             # Shared upstream JWT minting & passthrough guard
│   │   ├── backendClient.ts           # Resilient FastAPI/custom-backend adapters & fallback
│   │   ├── dataLocalization.ts
│   │   ├── jwt.ts / jwt.js
│   │   ├── sentimentEngine.ts
│   │   ├── serverData.ts
│   │   ├── translations.ts
│   │   ├── urlSecurity.ts
│   │   └── webauthnClient.ts
│   ├── services/
│   │   ├── apiClient.ts
│   │   ├── endpoints.ts
│   │   └── index.ts
│   ├── stores/
│   │   └── dashboardStore.ts
│   └── types/
│       └── dashboard.ts
├── tests/                             # Node test suite (10 files, 88 tests across 23 suites)
├── .env.example
├── .gitignore
├── .npmrc
├── .vercelignore
├── AGENTS.md
├── eslint.config.mjs
├── next.config.mjs
├── package.json
├── package-lock.json
├── postcss.config.mjs
├── tailwind.config.ts
├── tsconfig.json
└── vercel.json
```

---

## D. Prerequisites

- **Node.js**: `20.x` or `22.x+` LTS (`22.x` / `24.x` supported cleanly)
- **npm**: `10.x` or newer
- **Optional External Backend**: Any FastAPI / Express / custom HTTP backend reachable at `BACKEND_URL` (server BFF mode) or `NEXT_PUBLIC_API_BASE_URL` (direct client gateway mode). When no backend is running, fallback fixtures ensure UI routes and forms keep functioning smoothly.

---

## E. Installation Steps

```bash
npm install
```
*(Optional — regenerates `src/data/maharashtraGeo.generated.ts`:)*
```bash
npm run build:geo
```

---

## F. Environment Setup

Copy `.env.example` to `.env.local` (never commit `.env.local`):

```bash
cp .env.example .env.local
```
PowerShell:
```powershell
Copy-Item .env.example .env.local
```

### Environment Variables

| Variable | Scope | Required | Default / Example | Description |
|---|---|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | Browser + Server | Optional | `""` | Set to your backend origin (e.g., `https://api.example.com`) to route browser `src/services/` calls directly to that API host instead of Next.js `/api/*`. Leave blank to use the Next.js server proxy (recommended for CORS-free cookie/JWT integration). |
| `NEXT_PUBLIC_COPILOT_ENABLED` | Browser + Server | Optional | `true` | Set to `"false"` to hide the Nirdeshak AI Copilot drawer. |
| `BACKEND_URL` | Server only | Optional* | `http://127.0.0.1:8000` | Primary upstream backend URL read by Next.js `/api/*` and `/api/v1/*` route handlers. Set this to integrate your new backend immediately without changing frontend code. |
| `FASTAPI_BACKEND_URL` | Server only | Optional | `""` | Fallback upstream alias when `BACKEND_URL` is unset. |
| `JWT_SECRET` | Server only | Recommended | Dev fallback in `src/lib/jwt.ts` | HS256 secret signing local 12h Next.js session JWTs. Set a strong secret in production. |
| `FASTAPI_JWT_SECRET` | Server only | Recommended* | Dev fallback in `src/lib/backendAuth.ts` | Shared HS256 secret used by Next.js BFF handlers to mint/forward Bearer tokens (`sub`, `role`, `district_code`) to your upstream backend. |

---

## G. Running the Frontend

```bash
# Development server (http://localhost:3000)
npm run dev

# ESLint check
npm run lint

# TypeScript check
npx tsc --noEmit

# Unit & API contract tests (88 tests across 23 suites)
NODE_OPTIONS="--experimental-strip-types" npm test

# Production build & live pluggable-backend smoke check
npm run build
npm run verify:runtime
npm run start
```

---

## H. Complete Frontend Route & Endpoint Inventory

Every UI page route, internal Next.js API route (`/api/*`, `/api/v1/*`), upstream backend integration path (`BACKEND_URL`), and public asset route is documented below. All client HTTP/SSE communication goes through [`src/services/`](src/services/index.ts), and Next.js Route Handlers support pluggable backend integration via `BACKEND_URL` (server BFF) or `NEXT_PUBLIC_API_BASE_URL` (direct client host).

### 1. Frontend Page Routes (`28` App Router Pages + Metadata Icon)

*Note: All pages except `/login` render inside `DashboardLayout` (with auth rehydration via `/api/auth/me` and optional Nirdeshak Copilot via `/api/v1/copilot/*`). `src/middleware.ts` redirects authenticated sessions away from `/login` (`307`).*

| Route | Next.js Page / File | Render Mode | Screen Component | Primary APIs & Data Sources |
|---|---|---|---|---|
| `/` | `src/app/page.tsx` | Static (`○`) | `ThreeColumnDashboard` | `/api/dashboard/overview`, `/api/districts`, `/api/crisis/incidents`, `/api/ocr/stream`, `/api/news`, `/api/v1/ticker`, `/api/v1/copilot/*` |
| `/login` | `src/app/login/page.tsx` | Dynamic (`ƒ`) | `LoginScreen` | `/api/auth/login`, `/api/v1/auth/webauthn/login-options`, `/api/v1/auth/webauthn/verify-login` |
| `/dashboard` | `src/app/dashboard/page.tsx` | Static (`○`) | `ThreeColumnDashboard` | `/api/dashboard/overview`, `/api/districts`, `/api/crisis/incidents`, `/api/ocr/stream`, `/api/news`, `/api/v1/ticker` |
| `/districts` | `src/app/districts/page.tsx` | Static (`○`) | `DistrictsScreen` | `dashboardStore` (`/api/districts`, `/api/dashboard/overview`) + `maharashtraDistrictsData` |
| `/konkan-index` | `src/app/konkan-index/page.tsx` | Static (`○`) | `KonkanIndexScreen` | `/api/districts/points-lost` (`dashboardService.getDistrictPointsLost`) + `pointsLostData` |
| `/crisis` | `src/app/crisis/page.tsx` | Static (`○`) | `CrisisScreen` | `/api/crisis/incidents`, `/api/crisis/incidents/[id]/action` (`crisisService`) |
| `/fact-check` | `src/app/fact-check/page.tsx` | Static (`○`) | `FactCheckScreen` | `dashboardStore` (`/api/crisis/incidents`, `/api/crisis/incidents/[id]/action`) |
| `/live-events` | `src/app/live-events/page.tsx` | Static (`○`) | `LiveEventsScreen` | `/api/v1/transcription/stream` (SSE via `LiveAudioTranscriptionPanel`) + `liveEventsData` |
| `/live-news` | `src/app/live-news/page.tsx` | Static (`○`) | `LiveNewsScreen` | `dashboardStore` (`/api/ocr/stream`, `/api/news`) |
| `/newspaper` | `src/app/newspaper/page.tsx` | Static (`○`) | `NewspaperScreen` | `dashboardStore` + downloadable newspaper broadsheet & clippings store |
| `/media` | `src/app/media/page.tsx` | Static (`○`) | `MediaScreen` | `dashboardStore` + `newspaperClippingsData` |
| `/media-intelligence` | `src/app/media-intelligence/page.tsx` | Static (`○`) | `MediaIntelligenceScreen` | `dashboardStore` (`/api/ocr/stream`, `/api/districts`) |
| `/press-releases` | `src/app/press-releases/page.tsx` | Static (`○`) | `PressReleasesScreen` | `dashboardStore` + `dashboardData` + `lokrajyaArchiveData` |
| `/publications` | `src/app/publications/page.tsx` | Static (`○`) | `PublicationsScreen` | `dashboardStore` + `publicationsData` (5-language Lokrajya viewer) |
| `/advertisements` | `src/app/advertisements/page.tsx` | Static (`○`) | `AdvertisementsScreen` | `/api/v1/hoardings` (`mediaService.getHoardings`), `advertisementsData`, `maharashtraGeo.generated` |
| `/activities` | `src/app/activities/page.tsx` | Static (`○`) | `ActivitiesScreen` | `dashboardStore` |
| `/attendance` | `src/app/attendance/page.tsx` | Static (`○`) | `AttendanceScreen` | `dashboardStore` + `attendanceData` (position-segregated biometric roster) |
| `/reports` | `src/app/reports/page.tsx` | Static (`○`) | `ReportsScreen` | `/api/departments/daily-report` (`reportsService.getDailyReport`) |
| `/notifications` | `src/app/notifications/page.tsx` | Static (`○`) | `NotificationsScreen` | `dashboardStore` (`/api/crisis/incidents`, `/api/ocr/stream`) |
| `/profile` | `src/app/profile/page.tsx` | Static (`○`) | `ProfileScreen` | `/api/auth/login`, `/api/auth/logout`, `/api/auth/me` (`authService`) |
| `/settings` | `src/app/settings/page.tsx` | Static (`○`) | `SettingsScreen` | `/api/v1/auth/webauthn/{register-options,verify-registration,credentials,credentials/[id]}` |
| `/command-center` | `src/app/command-center/page.tsx` | Static (`○`) | `CommandCenterView` | `CoreOperationalSwitchDeck` + `dashboardStore` |
| `/command-center/pipeline-flow` | `src/app/command-center/pipeline-flow/page.tsx` | Static (`○`) | `PipelineFlowView` | `dashboardStore` + `telemetryLogsAndAuditData` |
| `/command-center/raw-ingestion` | `src/app/command-center/raw-ingestion/page.tsx` | Static (`○`) | `RawIngestionView` | `dashboardStore` + `RawEventStreamInspector` |
| `/system-monitoring` | `src/app/system-monitoring/page.tsx` | Static (`○`) | `TelemetryOperationsView` | `dashboardStore` + `telemetryLogsAndAuditData` |
| `/system-monitoring/pipeline-flow` | `src/app/system-monitoring/pipeline-flow/page.tsx` | Static (`○`) | `PipelineFlowView` | `dashboardStore` |
| `/system-monitoring/raw-ingestion` | `src/app/system-monitoring/raw-ingestion/page.tsx` | Static (`○`) | `RawIngestionView` | `dashboardStore` |
| `/sources/[type]/[id]` | `src/app/sources/[type]/[id]/page.tsx` | Dynamic (`ƒ`) | Source Proof Inspector | `/api/v1/sources/[type]/[id]` (`mediaService.getSourceDetail`) |
| `/icon.svg` | `src/app/icon.svg` | Static (`○`) | App Router Metadata Icon | Static SVG icon served directly |

### 2. Authentication & WebAuthn Passkeys APIs

| Endpoint | Method | Purpose | Request | Response | Auth | Used In | Status |
|---|---|---|---|---|---|---|---|
| `/api/auth/login` | `POST` | Authenticate officer; optionally delegates to `BACKEND_URL/api/auth/login` when configured, else validates local personas & mints 12h JWT + `maha_backend_token` | `{ username, pin }` | `{ success, message, token, ttlHours, expiresIn, user }` + HttpOnly cookies | None | `LoginScreen.tsx`, `ProfileScreen.tsx` (`authService.login`) | **Verified** (local flow + mock upstream call) |
| `/api/auth/logout` | `POST` | Notify configured backend `/api/auth/logout` (optional) and clear auth cookies | Empty | `{ success: true, message }` | None | `dashboardStore.ts` (`authService.logout`) | **Verified** |
| `/api/auth/me` | `GET` | Validate active session against configured backend `/api/auth/me` or local 12h JWT | Cookie / Bearer JWT | `{ authenticated: true, user, exp, iat }` or `401` | Cookie / Bearer JWT | `dashboardStore.ts` (`authService.me`) | **Verified** |
| `/api/v1/auth/webauthn/[...action]` | `GET`, `POST`, `DELETE` | Proxy FIDO2/WebAuthn passkey registration, login, credential listing & deletion to `BACKEND_URL/api/v1/auth/webauthn/*` | Path action + JSON (`{ username, display_name }` / `{ credential, challenge_token, label }`) or `?username=` | Upstream WebAuthn JSON; returns `503` `{ detail, registered: false, credentials: [] }` if unconfigured or offline | Forwarded or auto-minted HS256 Bearer | `webauthnClient.ts` (`webauthnService`), `LoginScreen.tsx`, `SettingsScreen.tsx` | **Mock-upstream verified / Offline 503 verified** |

### 3. Dashboard, Districts & Operations Reports APIs

| Endpoint | Method | Purpose | Request | Response | Auth | Used In | Status |
|---|---|---|---|---|---|---|---|
| `/api/dashboard/overview` | `GET` | Fetch KPI overview (`totalReleases`, `avgTAT`, `sentimentIndex`, `misinformationTickets`). Proxies custom `BACKEND_URL/api/dashboard/overview` (enveloped or flat JSON) or adapts `BACKEND_URL/api/v1/reports/district-performance` (`source: 'live_backend'`), falling back to `serverData.ts`. | Query: `role`, `district`, `division` | `{ success: true, source, data: OverviewMetricsData }` | Scoped Bearer auto-minted via `resolveBackendToken` | `dashboardStore.ts` (`dashboardService.getOverview`) | **Mock-upstream + fallback verified** |
| `/api/districts` | `GET` | Fetch 36-district leaderboard. Proxies custom `BACKEND_URL/api/districts` (enveloped, `districts[]`, or raw array) or adapts `BACKEND_URL/api/v1/reports/district-performance` with static KRA metadata merged cleanly. | Query: `role`, `district`, `division` | `{ success: true, count, source, data: DistrictData[] }` | Scoped Bearer auto-minted via `resolveBackendToken` | `dashboardStore.ts` (`dashboardService.getDistricts`) | **Mock-upstream + fallback verified** |
| `/api/districts/points-lost` | `GET` | Return Konkan points-lost breakdown (`BACKEND_URL/api/districts/points-lost` passthrough with static fallback) | None | `{ success: true, source, data: DistrictPointsLost[] }` | Scoped Bearer auto-minted via `resolveBackendToken` | `KonkanIndexScreen.tsx` (`dashboardService.getDistrictPointsLost`) | **Mock-upstream + fallback verified** |
| `/api/departments/daily-report` | `GET` | Fetch Konkan line-department operations report (`BACKEND_URL/api/departments/daily-report` passthrough with fallback) | None | `{ success: true, source, data }` | Scoped Bearer auto-minted via `resolveBackendToken` | `ReportsScreen.tsx` (`reportsService.getDailyReport`) | **Mock-upstream + fallback verified** |
| `/api/v1/districts/[code]/[section]` | `GET` | Proxy `BACKEND_URL/api/v1/districts/{code}/{positions\|hoardings\|clippings\|social\|tv}` with scoped Bearer auth | Path `code`, `section` | `{ status, district_code, total_*, <items>[], provenance }` (`400` invalid section) | Auto-minted HS256 Bearer | `mediaService.getDistrict*` | **Mock-upstream verified** |

### 4. Crisis Management, OCR & News Feeds APIs

| Endpoint | Method | Purpose | Request | Response | Auth | Used In | Status |
|---|---|---|---|---|---|---|---|
| `/api/crisis/incidents` | `GET` | Fetch crisis incidents (`BACKEND_URL/api/crisis/incidents` or `/api/v1/hermes/dm-pipelines` with fallback) | Query: `role`, `district` | `{ success: true, count, source, data: IncidentData[] }` | Scoped Bearer auto-minted | `dashboardStore.ts`, `CrisisScreen.tsx` (`crisisService.getIncidents`) | **Mock-upstream + fallback verified** |
| `/api/crisis/incidents/[id]/action` | `POST` | Dispatch rebuttal/advisory/edit action (`authorize`, `issue_advisory`, `request_edits`) to custom backend or `/api/v1/hermes/dm-pipelines/{id}/action` | `{ action, username, role }` | `{ success: true, source, message, data, backendConfirmation }` (`403` for `dio_desk`) | Role check + Scoped Bearer auto-minted | `dashboardStore.ts`, `CrisisScreen.tsx` (`crisisService.executeAction`) | **Mock-upstream + role validation verified** |
| `/api/ocr/stream` | `GET`, `POST` | Stream or ingest OCR wire dispatches (`BACKEND_URL/api/ocr/stream` passthrough with local store fallback) | `GET` query `sentiment`, `district`; `POST` `{ source, headline, headlineEn, headlineMr, district, sentiment }` | `{ success: true, source, count?, data }` | Scoped Bearer auto-minted | `dashboardStore.ts` (`dashboardService.getOcrStream`, `ingestOcrAlert`) | **Mock-upstream + fallback verified** |
| `/api/news` | `GET`, `POST` | Paginated news queue (`BACKEND_URL/api/news` passthrough with fallback) | `GET` query `district`, `sentiment`, `channel`, `verification`, `search`, `limit`, `page`; `POST` item JSON | `{ success, source, total, page, limit, totalPages, data }` | Scoped Bearer auto-minted | `LiveNewsQueue.tsx` (`newsService.list`) | **Mock-upstream + fallback verified** |

### 5. Media Ticker, Hoardings, Sources & Transcription APIs

| Endpoint | Method | Purpose | Request | Response | Auth | Used In | Status |
|---|---|---|---|---|---|---|---|
| `/api/v1/ticker` | `GET` | Proxy live breaking ticker dispatches from `BACKEND_URL/api/v1/ticker` with synthetic fallback | None | `{ status, total_items, is_live, provenance, items }` | Auto-minted HS256 Bearer | `BreakingNewsTicker.tsx` (`mediaService.getTicker`) | **Mock-upstream + fallback verified** |
| `/api/v1/hoardings` | `GET` | Proxy statewide outdoor scheme hoardings from `BACKEND_URL/api/v1/hoardings` with Bearer JWT auto-resolution | Query: `district_code`, `department_code`, `scheme` | `{ status, total_hoardings, hoardings, provenance }` | Scoped Bearer auto-minted | `AdvertisementsScreen.tsx` (`mediaService.getHoardings`) | **Mock-upstream + fallback verified** |
| `/api/v1/sources/[type]/[id]` | `GET` | Fetch source proof detail (`clipping`, `social`, `tv`, `hoarding`) from `BACKEND_URL/api/v1/sources/{type}/{id}` | Path `type`, `id` | Normalized `SourceDetailData` JSON or `404` | Auto-minted HS256 Bearer | `src/app/sources/[type]/[id]/page.tsx` (`mediaService.getSourceDetail`) | **Mock-upstream + offline 404 verified** |
| `/api/v1/transcription/stream` | `GET` | Proxy SSE live audio-to-text stream from `BACKEND_URL/api/v1/transcription/stream` (`503`/`502` when backend offline; UI runs fallback) | Query `channel` (default `tv_marathi_live`) | `text/event-stream` (`data: { segment }`) | Auto-minted HS256 Bearer | `LiveAudioTranscriptionPanel.tsx` on `/live-events` | **Mock-upstream SSE verified** |

### 6. Nirdeshak AI Copilot APIs

| Endpoint | Method | Purpose | Request | Response | Auth | Used In | Status |
|---|---|---|---|---|---|---|---|
| `/api/v1/copilot/query` | `POST` | Proxy SSE AI Copilot query to `BACKEND_URL/api/v1/copilot/query`; falls back to built-in OpenUI SSE synthesizer when offline | `{ query: string }` | `text/event-stream` (`status`, `chunk`, `done` + `view_spec`) | Minted HS256 Bearer (`FASTAPI_JWT_SECRET`) or `/api/v1/auth/token` | `CopilotDrawer.tsx` (`copilotService.queryStream`) | **Proxy passthrough (`POST /api/v1/copilot/chat` mock verified) + local synthesizer** |
| `/api/v1/copilot/memory` | `GET`, `DELETE` | Fetch or purge officer Copilot memory (`BACKEND_URL/api/v1/copilot/memory`) | Officer session | `{ preferences: Array<{ id, memory }> }` / `{ status }` | Minted HS256 Bearer | `CopilotDrawer.tsx` (`copilotService.getMemory`, `clearMemory`) | **Fail-open verified** |
| `/api/v1/copilot/feedback` | `POST` | Submit Copilot rating (`thumbs_up` / `thumbs_down`) | `{ run_id, rating }` | `{ status }` | Minted HS256 Bearer | `CopilotDrawer.tsx` (`copilotService.submitFeedback`) | **Fail-open verified** |

### 7. Upstream Backend Target Paths (`BACKEND_URL` / `BACKEND_ENDPOINTS`)

When `BACKEND_URL` (or `FASTAPI_BACKEND_URL`) is set, Next.js server handlers call these upstream endpoints on your backend service:

| Upstream Path (`BACKEND_URL + ...`) | Method(s) | Invoked By / Adapter | Purpose |
|---|---|---|---|
| `/api/v1/auth/token` | `POST` | `resolveBackendToken()` (`src/lib/backendAuth.ts`) | Fallback upstream JWT exchange if local `FASTAPI_JWT_SECRET` signing fails |
| `/api/v1/reports/district-performance` | `GET` | `getLiveOverviewMetrics()`, `getLiveDistricts()` | EUREKA district performance leaderboard & aggregate KPI adapter |
| `/api/v1/hermes/dm-pipelines` | `GET` | `getLiveIncidents()` | EUREKA Hermes crisis pipeline incident feed |
| `/api/v1/hermes/dm-pipelines/{incidentId}/action` | `POST` | `executeLiveIncidentAction()` | EUREKA Hermes rebuttal / advisory / edit action dispatch |
| `/api/v1/ticker` | `GET` | `getLiveTickerItems()` | Live breaking news ticker stream |
| `/api/v1/hoardings` | `GET` | `getStatewideHoardings()` | Statewide outdoor hoarding & billboard inventory |
| `/api/v1/districts/{code}/{section}` | `GET` | `getDistrictPositions()`, `getDistrictHoardings()`, `getDistrictClippings()`, `getDistrictSocial()`, `getDistrictTv()` | Per-district telemetry sections |
| `/api/v1/sources/{type}/{id}` | `GET` | `getSourceDetail()` | Canonical clipping / social / TV / hoarding source item detail |
| `/api/v1/transcription/stream?channel=...` | `GET` (SSE) | `/api/v1/transcription/stream/route.ts` | Live Marathi/English broadcast audio-to-text SSE stream |
| `/api/v1/auth/webauthn/{actionPath}` | `GET`, `POST`, `DELETE` | `/api/v1/auth/webauthn/[...action]/route.ts` | FIDO2 / WebAuthn registration, login, credential list & removal |
| `/api/v1/copilot/{actionPath}` | `GET`, `POST`, `DELETE` | `/api/v1/copilot/[...path]/route.ts` | Copilot SSE query stream, officer preference memory & feedback |
| `/api/{auth/*,dashboard/overview,districts*,crisis/incidents*,news,ocr/stream,departments/daily-report}` | `GET`, `POST` | `tryProxyToConfiguredBackend()` | Direct REST passthrough when your new backend mirrors Next.js `/api/*` paths |

### 8. Public Static & Media Endpoints (`public/`)

| Public URL | Source Directory / File | Used In |
|---|---|---|
| `/MAHAGOV_ICON.svg` | `public/MAHAGOV_ICON.svg` | Government emblem in `Header`, `LoginScreen`, `ReportsScreen` |
| `/favicon.svg`, `/icon.svg` | `public/favicon.svg`, `public/icon.svg`, `src/app/icon.svg` | Browser favicon & metadata icon |
| `/hoardings/*.svg` | `public/hoardings/*.svg` (generated via `scripts/generate-hoardings.mjs`) | Scheme hoarding creatives in `AdvertisementsScreen` & source previews |
| `/videos/*` | `public/videos/*` | Local broadcast/video preview assets in media views |

---

## I. Integrating Your New Backend

You can connect any new backend (FastAPI, Express, Go, etc.) using **either** pattern without rewriting UI components:

### Option 1: Server-Side BFF Proxy (Recommended)
Set `BACKEND_URL` (and `FASTAPI_JWT_SECRET` if using JWT auth) in `.env.local` or your deployment host:
```env
BACKEND_URL=https://api.your-new-backend.com
FASTAPI_JWT_SECRET=your-shared-hs256-secret
```
- **If your backend exposes Next.js-compatible paths** (`/api/dashboard/overview`, `/api/districts`, `/api/crisis/incidents`, `/api/crisis/incidents/{id}/action`, `/api/ocr/stream`, `/api/news`, `/api/departments/daily-report`, `/api/districts/points-lost`, `/api/auth/login`, `/api/auth/me`): `tryProxyToConfiguredBackend()` transparently forwards requests with `Authorization: Bearer <token>` and serves your backend's live responses across the entire UI.
- **If your backend exposes EUREKA `/api/v1/*` paths** (`/api/v1/reports/district-performance`, `/api/v1/hermes/dm-pipelines*`, `/api/v1/hoardings`, `/api/v1/ticker`, `/api/v1/sources/*`, `/api/v1/transcription/stream`, `/api/v1/auth/webauthn/*`, `/api/v1/copilot/*`): `backendClient.ts` adapts those payloads automatically into frontend types (`DistrictData`, `IncidentData`, `OverviewMetricsData`) while keeping BFF fallback behavior if any endpoint returns non-2xx.

### Option 2: Direct Browser API Gateway
Set `NEXT_PUBLIC_API_BASE_URL=https://api.your-new-backend.com` in `.env.local`. Browser calls in `src/services/apiClient.ts` will target `${NEXT_PUBLIC_API_BASE_URL}/api/*` directly. Your backend must return CORS headers allowing your frontend origin (`Access-Control-Allow-Origin`, `Access-Control-Allow-Headers: Content-Type, Authorization, Accept`, and `Access-Control-Allow-Credentials: true` if cookies are used).

---

## J. Build & Deployment

```bash
npm run lint
npx tsc --noEmit
npm test
npm run build
```
Configured for Vercel via [`vercel.json`](vercel.json) (`framework: "nextjs"`, `buildCommand: "npm run build"`) and automated GitHub Actions via:
- [`.github/workflows/frontend-lint-typecheck.yml`](.github/workflows/frontend-lint-typecheck.yml)
- [`.github/workflows/frontend-test.yml`](.github/workflows/frontend-test.yml)
- [`.github/workflows/frontend-build.yml`](.github/workflows/frontend-build.yml)
- [`.github/workflows/frontend-smoke.yml`](.github/workflows/frontend-smoke.yml)

---

## K. Troubleshooting

- **`BACKEND_URL` pointing to `localhost:3000` (same port as Next.js)**: `shouldAttemptBackendRequest()` automatically skips self-referential loops and falls back safely. Always run your backend on a separate port (e.g., `:8000`) or domain.
- **Tests importing `.ts` files (`tests/url_security.test.mjs`) on older Node 20.x**: Run with `NODE_OPTIONS="--experimental-strip-types" npm test` (Node `22.18+` / `24.x` supports this natively).
- **Peer dependency warnings during `npm install`**: `.npmrc` configures `legacy-peer-deps=true` for React 19 library compatibility.

---

## L. Project Status

- Frontend-only architecture with all backend/container/duplicate files removed and zero unreachable source files in `src/`.
- Centralized API layer (`src/services/`) and bidirectional upstream backend passthrough (`src/lib/backendAuth.ts` + `src/lib/backendClient.ts`) ready for immediate backend integration.
