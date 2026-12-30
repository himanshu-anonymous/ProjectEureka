// Typed endpoint wrappers for all BFF / FastAPI routes (no '@/' aliases for Node strip-types compatibility).

import { apiRequest, apiRequestRaw, apiSafe, DISTRICT_FEED_TIMEOUT_MS, type ApiSafeResult } from './client.ts';
import type { Activity } from '../lib/activity.ts';
import type { PublicRecords, VideoChannel } from '../lib/publicRecords.ts';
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

// ===== Verification desk =====

export type VerificationStatus = 'UNVERIFIED' | 'VERIFIED' | 'DISPUTED';

export interface VerificationRights {
  can_verify: boolean;
  can_manage: boolean;
  proof_kinds: Record<string, string[]>;
}

export interface VerificationItem {
  id: string;
  title: string;
  summary: string;
  district_code: string | null;
  verification_status: VerificationStatus;
  published_at: string;
  outlet: string | null;
  source_url: string | null;
  has_open_case?: boolean;
}

export interface VerificationProof {
  id: string;
  kind: string;
  title: string | null;
  issuer: string | null;
  reference: string | null;
  issued_on: string | null;
  url: string | null;
  quote: string;
  mime_type: string | null;
  size_bytes: number | null;
  added_by: string;
}

export interface VerificationCase {
  id: string;
  decision: VerificationStatus;
  reason: string;
  state: 'open' | 'published' | 'withdrawn';
  previous_verification: VerificationStatus;
  opened_by: string;
  opened_at: string;
  checks: Array<{ code: string; result: 'pass' | 'warn' | 'fail'; message: string; proof_id: string | null }> | null;
  closed_by: string | null;
  closed_at: string | null;
  proofs: VerificationProof[];
}

/** Recent news and releases for the officer's area. */
export function getActivity(signal?: AbortSignal): Promise<Activity> {
  return apiRequest('/api/v1/activity', { signal });
}

/** Published grievance, hoarding and office records with their sources. */
export function getPublicRecords(signal?: AbortSignal): Promise<PublicRecords> {
  return apiRequest('/api/v1/public-records', { signal });
}

export function getOfficialVideos(signal?: AbortSignal): Promise<{ channels: VideoChannel[] }> {
  return apiRequest('/api/v1/public-records/videos', { signal, timeoutMs: 20_000 });
}

export interface RumourReport {
  id: string;
  claim: string;
  district_code: string;
  seen_on: string;
  link: string | null;
  details: string;
  reported_by: string;
  reported_at: string;
  answer_by: string;
  open: boolean;
  late: boolean;
  verdict: 'false' | 'true' | null;
  answer: string | null;
  sample: boolean;
}

export interface Rumours {
  districts: Array<{ code: string; name_en: string; name_mr: string }>;
  can_answer: boolean;
  reports: RumourReport[];
  suggestions: Array<{ title: string; outlet: string | null; url: string | null }>;
}

export function getRumours(signal?: AbortSignal): Promise<Rumours> {
  return apiRequest('/api/v1/rumours', { signal });
}

export function reportRumour(body: Pick<RumourReport, 'claim' | 'district_code' | 'seen_on' | 'link' | 'details'>): Promise<RumourReport> {
  return apiRequest('/api/v1/rumours', { method: 'POST', body });
}

export function answerRumour(id: string, verdict: 'false' | 'true', answer: string): Promise<RumourReport> {
  return apiRequest(`/api/v1/rumours/${id}/answer`, { method: 'POST', body: { verdict, answer } });
}

const VERIFICATION = '/api/v1/verification';
/** A recheck opens the linked pages, which can be slow. */
const RECHECK_TIMEOUT_MS = 90_000;

export function getVerificationRights(signal?: AbortSignal): Promise<VerificationRights> {
  return apiRequest(`${VERIFICATION}/me`, { signal });
}

export function getVerificationItems(state: VerificationStatus, q: string, signal?: AbortSignal): Promise<VerificationItem[]> {
  return apiRequest(`${VERIFICATION}/events`, { query: { state, q }, signal });
}

export function getVerificationHistory(id: string, signal?: AbortSignal): Promise<{ event: VerificationItem; cases: VerificationCase[] }> {
  return apiRequest(`${VERIFICATION}/events/${id}`, { signal });
}

export function openVerificationCase(id: string, decision: VerificationStatus, reason: string): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/events/${id}/cases`, { method: 'POST', body: { decision, reason } });
}

export function addVerificationProof(caseId: string, form: FormData): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/cases/${caseId}/proofs`, { method: 'POST', body: form, timeoutMs: RECHECK_TIMEOUT_MS });
}

export function removeVerificationProof(caseId: string, proofId: string): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/cases/${caseId}/proofs/${proofId}`, { method: 'DELETE' });
}

export function verificationProofUrl(caseId: string, proofId: string): string {
  return `${VERIFICATION}/cases/${caseId}/proofs/${proofId}/file`;
}

export function recheckVerificationCase(caseId: string): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/cases/${caseId}/recheck`, { method: 'POST', timeoutMs: RECHECK_TIMEOUT_MS });
}

export function publishVerificationCase(caseId: string, warningsChecked: boolean): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/cases/${caseId}/publish`, { method: 'POST', body: { warnings_checked: warningsChecked } });
}

export function withdrawVerificationCase(caseId: string): Promise<VerificationCase> {
  return apiRequest(`${VERIFICATION}/cases/${caseId}/withdraw`, { method: 'POST' });
}

export function getVerificationOfficers(signal?: AbortSignal): Promise<Array<{ username: string; granted_by: string }>> {
  return apiRequest(`${VERIFICATION}/officers`, { signal });
}

export function addVerificationOfficer(username: string): Promise<{ username: string }> {
  return apiRequest(`${VERIFICATION}/officers`, { method: 'POST', body: { username } });
}

export function removeVerificationOfficer(username: string): Promise<void> {
  return apiRequest(`${VERIFICATION}/officers/${encodeURIComponent(username)}`, { method: 'DELETE' });
}

export interface HeadlineAnswer {
  district: string;
  tone: string;
}

export interface HeadlineChecks {
  total: number;
  done: number;
  size: number;
  available?: number;
  next: { id: string; title: string; summary: string; outlet: string | null; source_url: string | null; published_at: string } | null;
  result: {
    tone: { checked: number; right: number | null; opposite: number };
    district: { checked: number; named: number; right_when_named: number | null; found: number | null };
    finished_at: string;
    checked_by: number;
  } | null;
}

export function getHeadlineChecks(): Promise<HeadlineChecks> {
  return apiRequest(`${VERIFICATION}/headline-checks`);
}

export function drawHeadlineChecks(): Promise<{ total: number }> {
  return apiRequest(`${VERIFICATION}/headline-checks`, { method: 'POST' });
}

export function saveHeadlineCheck(id: string, answer: HeadlineAnswer): Promise<{ id: string }> {
  return apiRequest(`${VERIFICATION}/headline-checks/${id}`, { method: 'POST', body: answer });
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
