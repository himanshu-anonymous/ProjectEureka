# PROJECT EUREKA — FRONTEND INTEGRATION CONTRACT
**Document Identifier:** `EUREKA-CONTRACT-2026-001`  
**Date:** 2026-11-03  
**Audience:** Frontend Development Team & Full-Stack Engineers  
**Target Client:** Next.js 15 / React 19 Maha-Command Center (MCC)  
**Status:** FROZEN INTERFACE SPECIFICATION  

---

## 1. FRONTEND INDEPENDENCE & ARCHITECTURAL SEPARATION

The Project EUREKA backend is completely decoupled from the frontend. It exposes a self-contained, stateless RESTful HTTP API documented by an OpenAPI 3.1 schema.

The backend can be built, tested, migrated, and deployed without any dependency on Next.js, Node.js, or frontend build artifacts.

---

## 2. API BASE URL & ENVIRONMENT CONFIGURATION

The frontend client connects to the backend through a single configurable environment variable:

```env
# Frontend .env.local / production environment
NEXT_PUBLIC_API_URL=https://api.eureka.dgipr.gov.in
# Or internal container/tunnel URL for server-side Next.js fetches
BACKEND_INTERNAL_URL=http://127.0.0.1:8000
```

### Next.js Proxy & Rewrites (Recommended for WebAuthn & Cookie Isolation)
In `frontend/MCC/next.config.js` (or `next.config.mjs`):
```javascript
module.exports = {
  async rewrites() {
    return [
      {
        source: '/api/backend/:path*',
        destination: `${process.env.BACKEND_INTERNAL_URL || 'http://127.0.0.1:8000'}/api/:path*`,
      },
    ];
  },
};
```

---

## 3. CORS & SECURITY REQUIREMENTS

- **CORS Allowed Origins:** In production, restricted to trusted command center domains:
  - `https://mcc.eureka.dgipr.gov.in`
  - `https://eureka.dgipr.gov.in`
  - `http://localhost:3000` (development only)
- **Allowed Methods:** `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`
- **Allowed Headers:** `Authorization`, `Content-Type`, `Accept`, `X-Requested-With`, `X-District-Code`
- **Credentials Support:** `allow_credentials=True` enabled for WebAuthn session cookies and security tokens.

---

## 4. AUTHENTICATION & RBAC CONTRACT

### 1. Token Format & Header
All protected endpoints require an HTTP `Authorization` header containing a standard JWT Bearer token:
```http
Authorization: Bearer <jwt-token>
```

### 2. Token Claims Schema
```json
{
  "sub": "operator_username",
  "role": "OPERATOR",
  "district_code": "MH-PUN",
  "exp": 1793737900
}
```

### 3. Role-Based Access Control (RBAC) Hierarchy
- `SUPER_ADMIN`: Complete system access, configuration, and worker controls.
- `DIRECTOR_GENERAL`: Read access to statewide composite scores, executive Hermes dossiers, and decision pipelines.
- `DISTRICT_OFFICER`: Read/Write access scoped to specific `district_code` for verification, local pipelines, and rebuttal approvals.
- `OPERATOR`: Ingestion triggers, manual clipping tags, and report submissions.
- `ANALYST`: Query-only access to trends, sentiment metrics, and raw fact checks.

### 4. Authentication Endpoints
| Method | Endpoint | Description | Request Body | Response |
|---|---|---|---|---|
| `POST` | `/api/v1/auth/token` | Dev / Operator Token Generation | `{"username": "string", "role": "OPERATOR", "district_code": "MH-01"}` | `{"access_token": "...", "token_type": "bearer", "role": "..."}` |
| `POST` | `/api/v1/auth/webauthn/register-options` | Generate biometric registration challenge | `{"username": "string"}` | WebAuthn PublicKeyCredentialCreationOptions |
| `POST` | `/api/v1/auth/webauthn/verify-registration` | Verify and store WebAuthn credential public key | Credential creation response | `{"status": "registered", "credential_id": "..."}` |
| `POST` | `/api/v1/auth/webauthn/login-options` | Generate biometric login challenge | `{"username": "string"}` | WebAuthn PublicKeyCredentialRequestOptions |
| `POST` | `/api/v1/auth/webauthn/verify-login` | Verify biometric assertion and issue JWT | Credential assertion response | `{"access_token": "...", "token_type": "bearer"}` |
| `GET` | `/api/v1/auth/webauthn/credentials` | List registered credentials for active user | None (Bearer Token) | `[{"credential_id": "...", "created_at": "..."}]` |
| `DELETE` | `/api/v1/auth/webauthn/credentials/{id}` | Revoke a registered biometric credential | None (Bearer Token) | `{"status": "deleted"}` |

---

## 5. COMPLETE API ENDPOINT CATALOG

### 1. System Health & Telemetry
- `GET /health` and `GET /api/v1/health`
  - Response (200 OK):
    ```json
    {
      "status": "healthy",
      "engine": "Project EUREKA (DGIPR Maha-Command Center)",
      "subsystems": {
        "postgresql_16": "online",
        "neo4j_graph": "online",
        "open_ui_copilot": {
          "status": "ok",
          "model": "gemini-2.0-flash",
          "memory_enabled": false
        }
      }
    }
    ```

### 2. Scoring & District Leaderboard
- `GET /api/v1/scoring/leaderboard`
  - Returns statewide 36-district leaderboard sorted by composite score (0–100).
- `GET /api/v1/scoring/district/{district_id}`
  - Returns detailed 4-pillar breakdown (Volume 30%, Sentiment 30%, Severity 20%, Crisis SLA 20%) for a district.
- `GET /api/v1/scoring/latest`
  - Returns most recent state-level score calculation snapshot.
- `POST /api/v1/scoring/calculate`
  - Triggers on-demand recalculation across all districts.

### 3. Hermes Executive Pipeline & Action
- `GET /api/v1/hermes/dm-queue/{district_code}`
  - Retrieves active DM pipeline queue for District Collector verification.
- `GET /api/v1/hermes/dm-pipelines`
  - Lists all active multi-stage communication tickets.
- `POST /api/v1/hermes/dm-pipelines/{ticket_id}/action`
  - Actions: `APPROVE_REBUTTAL`, `ESCALATE_CRISIS`, `DISMISS_ALERT`, `REQUEST_FACT_CHECK`.
- `GET /api/v1/hermes/dossiers/{dossier_type}`
  - Retrieves structured executive briefing dossiers (`morning_brief`, `crisis_flash`, `daily_wrap`).
- `POST /api/v1/hermes/execute`
  - Dispatches automated WhatsApp/SMS/Email notifications to designated district officers.
- `POST /api/v1/hermes/translate`
  - Translates executive text between Marathi (`mr`) and English (`en`).

### 4. Media Ingestion & Clipping Feeds
- `GET /api/v1/districts/{code}/clippings`: Print media clippings for a district.
- `GET /api/v1/districts/{code}/tv`: Broadcast TV news alerts and transcript extracts.
- `GET /api/v1/districts/{code}/social`: Social media posts (Twitter/X, Facebook, YouTube).
- `GET /api/v1/districts/{code}/hoardings`: Outdoor government campaign compliance audit.
- `GET /api/v1/ticker`: Real-time breaking news alert ticker stream.

### 5. AI Copilot (Open-UI Chat & Retrieval)
- `POST /api/v1/copilot/query`
  - Payload: `{"query": "Summarize water scarcity sentiment in Marathwada", "district_code": "MH-AU"}`
  - Response: Grounded response with citations, source links, and confidence scores.
- `GET /api/v1/copilot/memory`: Lists active conversation context.
- `DELETE /api/v1/copilot/memory`: Clears active session memory.

### 6. Speech-to-Text Audio Transcription
- `POST /api/v1/transcription/chunk`: Uploads audio chunk (WAV, MP3, OGG, WebM) for real-time multilingual transcription via Gemini.
- `GET /api/v1/transcription/history`: Retrieves completed transcriptions.
- `GET /api/v1/transcription/stream`: Server-Sent Events (SSE) stream for live audio feed monitoring.

---

## 6. FRONTEND PREREQUISITES & INTEGRATION STEPS

1. **Node.js Environment:** Node.js 20 LTS or Node.js 22 LTS.
2. **Package Manager:** `npm` or `pnpm`.
3. **Authentication Token Persistence:** Store JWT access token in `HttpOnly, Secure, SameSite=Strict` cookies or in-memory React state with refresh fallback.
4. **Error Handling Contract:**
   - Standard HTTP 401: Redirect to `/login`.
   - Standard HTTP 403: Display "Unauthorized Role" modal.
   - Standard HTTP 422: Display Pydantic field validation errors.
   - Standard HTTP 500: Display user-friendly system notification with request ID.
