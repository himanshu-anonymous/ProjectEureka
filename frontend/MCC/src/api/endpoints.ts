// Typed endpoint wrappers for all BFF / FastAPI routes (no '@/' aliases for Node strip-types compatibility).

import { apiRequest, apiRequestRaw, apiSafe, DISTRICT_FEED_TIMEOUT_MS, type ApiSafeResult } from './client.ts';
import type {
  ActiveAlertsResponse,
  PrintClippingRequestPayload,
  PrintClippingResponse,
  RebuttalFeedbackResponse,
  StgnnForecastResponse,
  OCRRecord,
} from '../types/dashboard.ts';
import type {
  ApiEnvelope,
  AuthLoginPayload,
  AuthLoginResponse,
  AuthMeResponse,
  CopilotFeedbackPayload,
  CopilotMemoryResponse,
  DistrictsListResponse,
  IncidentActionPayload,
  IncidentActionResponse,
  IncidentsListResponse,
  OcrCreatePayload,
  OcrStreamResponse,
  OverviewMetricsResponse,
  PointsLostItem,
  SourceDetailResponse,
  TickerResponse,
  WebAuthnCredentialRecord,
  WebAuthnLoginOptionsResponse,
  WebAuthnRegisterOptionsResponse,
  WebAuthnVerifyLoginResponse,
} from '../types/api.ts';

// ===== Auth =====

export function loginOfficer(payload: AuthLoginPayload): Promise<AuthLoginResponse> {
  return apiRequest<AuthLoginResponse>('/api/auth/login', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

export function logoutOfficer(): Promise<{ success?: boolean }> {
  return apiRequest<{ success?: boolean }>('/api/auth/logout', {
    method: 'POST',
    retries: 0,
  });
}

export function getCurrentSession(token?: string | null): Promise<AuthMeResponse> {
  return apiRequest<AuthMeResponse>('/api/auth/me', {
    method: 'GET',
    token,
    retries: 0,
  });
}

// ===== Dashboard & Districts =====

export function getOverviewMetrics(params: {
  role?: string;
  district?: string;
  division?: string;
}): Promise<ApiEnvelope<OverviewMetricsResponse>> {
  return apiRequest<ApiEnvelope<OverviewMetricsResponse>>('/api/dashboard/overview', {
    timeoutMs: DISTRICT_FEED_TIMEOUT_MS,
    query: params,
  });
}

export function getDistricts(params: {
  role?: string;
  district?: string;
  division?: string;
}): Promise<DistrictsListResponse> {
  return apiRequest<DistrictsListResponse>('/api/districts', {
    timeoutMs: DISTRICT_FEED_TIMEOUT_MS,
    query: params,
  });
}

export function getDistrictPointsLost(signal?: AbortSignal): Promise<ApiEnvelope<PointsLostItem[]>> {
  return apiRequest<ApiEnvelope<PointsLostItem[]>>('/api/districts/points-lost', {
    signal,
  });
}

export interface DistrictReleasesResponse {
  total: number;
  by_period: Array<{ period: string; count: number }>;
  hits: Array<{ title: string; date: string; source_url: string | null }>;
}

export function getDistrictReleases(code: string, signal?: AbortSignal): Promise<DistrictReleasesResponse> {
  return apiRequest<DistrictReleasesResponse>(`/api/v1/districts/${code}/releases`, { signal });
}

// ===== Crisis & OCR =====

export function getIncidents(params: {
  role?: string;
  district?: string;
}): Promise<IncidentsListResponse> {
  return apiRequest<IncidentsListResponse>('/api/crisis/incidents', {
    query: params,
  });
}

export function executeIncidentAction(
  incidentId: string,
  payload: IncidentActionPayload
): Promise<IncidentActionResponse> {
  return apiRequest<IncidentActionResponse>(
    `/api/crisis/incidents/${encodeURIComponent(incidentId)}/action`,
    {
      method: 'POST',
      body: payload,
      retries: 0,
    }
  );
}

export function getOcrFeed(params: { sentiment?: string }): Promise<OcrStreamResponse> {
  return apiRequest<OcrStreamResponse>('/api/ocr/stream', {
    query: params,
  });
}

export function createOcrEntry(payload: OcrCreatePayload): Promise<ApiEnvelope<OCRRecord>> {
  return apiRequest<ApiEnvelope<OCRRecord>>('/api/ocr/stream', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

// ===== Ticker & Source Details =====

export function getTickerItems(signal?: AbortSignal): Promise<TickerResponse> {
  return apiRequest<TickerResponse>('/api/v1/ticker', {
    signal,
  });
}

export function getSourceDetailById(
  type: string,
  id: string,
  signal?: AbortSignal
): Promise<SourceDetailResponse> {
  return apiRequest<SourceDetailResponse>(
    `/api/v1/sources/${encodeURIComponent(type)}/${encodeURIComponent(id)}`,
    { signal }
  );
}

// ===== Live FastAPI Governance Endpoints =====

export function getActiveAlerts(
  params: {
    district_code?: string;
    lookback_hours?: number;
    min_events?: number;
    page?: number;
    page_size?: number;
  } = {},
  token?: string | null,
  signal?: AbortSignal
): Promise<ApiSafeResult<ActiveAlertsResponse>> {
  return apiSafe<ActiveAlertsResponse>(
    '/api/v1/alerts/active',
    { method: 'GET', query: params, token, signal },
    'Failed to load active alerts'
  );
}

export function getRebuttalFeedbackLoop(
  params: {
    district_code?: string;
    page?: number;
    page_size?: number;
  } = {},
  token?: string | null,
  signal?: AbortSignal
): Promise<ApiSafeResult<RebuttalFeedbackResponse>> {
  return apiSafe<RebuttalFeedbackResponse>(
    '/api/v1/hermes/feedback-loop',
    { method: 'GET', query: params, token, signal },
    'Failed to load feedback loop'
  );
}

export function postPrintClipping(
  payload: PrintClippingRequestPayload,
  token?: string | null
): Promise<ApiSafeResult<PrintClippingResponse>> {
  return apiSafe<PrintClippingResponse>(
    '/api/v1/ingestion/print-clipping',
    // Allow the proxy's 12s OCR deadline plus upload and response time.
    { method: 'POST', body: payload, token, retries: 0, timeoutMs: 20_000 },
    'Print clipping submission failed'
  );
}

export function getStgnnRiskForecast(
  params: { district_code?: string; probe_copilot?: number } = {},
  token?: string | null,
  signal?: AbortSignal
): Promise<ApiSafeResult<StgnnForecastResponse>> {
  return apiSafe<StgnnForecastResponse>(
    '/api/v1/predictive/stgnn',
    { method: 'GET', query: params, token, signal, retries: params.probe_copilot === 1 ? 0 : undefined },
    'Failed to load STGNN risk forecast'
  );
}

// ===== Nirdeshak Copilot =====

export function getCopilotMemory(token?: string | null): Promise<CopilotMemoryResponse> {
  return apiRequest<CopilotMemoryResponse>('/api/v1/copilot/memory', {
    method: 'GET',
    token,
    retries: 0,
  });
}

export function deleteCopilotMemory(token?: string | null): Promise<void> {
  return apiRequest<void>('/api/v1/copilot/memory', {
    method: 'DELETE',
    token,
    retries: 0,
  });
}

export function openCopilotQueryStream(
  query: string,
  token?: string | null,
  signal?: AbortSignal
): Promise<Response> {
  return apiRequestRaw('/api/v1/copilot/query', {
    method: 'POST',
    body: { query },
    token,
    signal,
    timeoutMs: 60_000,
    retries: 0,
  });
}

export function sendCopilotFeedback(
  payload: CopilotFeedbackPayload,
  token?: string | null
): Promise<void> {
  return apiRequest<void>('/api/v1/copilot/feedback', {
    method: 'POST',
    body: payload,
    token,
    retries: 0,
  });
}

// ===== WebAuthn Biometrics =====

export function postWebAuthnRegisterOptions(payload: {
  username: string;
  display_name: string;
}): Promise<WebAuthnRegisterOptionsResponse> {
  return apiRequest<WebAuthnRegisterOptionsResponse>('/api/v1/auth/webauthn/register-options', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

export function postWebAuthnVerifyRegistration(payload: {
  credential: unknown;
  challenge_token: string;
  label: string;
}): Promise<{ credential_id?: string }> {
  return apiRequest<{ credential_id?: string }>('/api/v1/auth/webauthn/verify-registration', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

export function postWebAuthnLoginOptions(payload: {
  username: string;
}): Promise<WebAuthnLoginOptionsResponse> {
  return apiRequest<WebAuthnLoginOptionsResponse>('/api/v1/auth/webauthn/login-options', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

export function postWebAuthnVerifyLogin(payload: {
  credential: unknown;
  challenge_token: string;
  username: string;
}): Promise<WebAuthnVerifyLoginResponse> {
  return apiRequest<WebAuthnVerifyLoginResponse>('/api/v1/auth/webauthn/verify-login', {
    method: 'POST',
    body: payload,
    retries: 0,
  });
}

export function getWebAuthnCredentials(
  username: string
): Promise<{ credentials?: WebAuthnCredentialRecord[] }> {
  return apiRequest<{ credentials?: WebAuthnCredentialRecord[] }>(
    '/api/v1/auth/webauthn/credentials',
    { query: { username } }
  );
}

export function deleteWebAuthnCredentialById(credentialId: string): Promise<void> {
  return apiRequest<void>(
    `/api/v1/auth/webauthn/credentials/${encodeURIComponent(credentialId)}`,
    { method: 'DELETE', retries: 0 }
  );
}
