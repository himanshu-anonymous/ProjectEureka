import type {
  AuthUser,
  UserRole,
  DistrictData,
  IncidentData,
  NewsQueueItem,
  OCRRecord,
  TickerItemData,
  SchemeHoardingData,
  DistrictPositionData,
  ClippingData,
  SocialPostData,
  TvClipData,
  SourceDetailData,
} from '@/types/dashboard';
import type { OverviewMetricsData } from '@/stores/dashboardStore';
import type { DistrictPointsLost } from '@/data/pointsLostData';
import type { KONKAN_DAILY_OPERATIONS_REPORT } from '@/lib/serverData';
import {
  API_ENDPOINTS,
  buildPublicApiUrl,
} from './endpoints';
import { apiFetchRaw, deleteJson, getJson, postJson } from './apiClient';

export * from './endpoints';
export * from './apiClient';

export interface LoginRequestPayload {
  username: string;
  pin: string;
}

export interface LoginResponse {
  success: boolean;
  token: string;
  user: AuthUser;
  message?: string;
}

export interface AuthMeResponse {
  authenticated: boolean;
  user: AuthUser;
}

export interface OverviewApiResponse {
  success: boolean;
  data: OverviewMetricsData;
}

export interface DistrictsApiResponse {
  success: boolean;
  count: number;
  data: DistrictData[];
  source?: string;
}

export interface DistrictPointsLostResponse {
  success: boolean;
  count: number;
  data: DistrictPointsLost[];
}

export interface IncidentsApiResponse {
  success: boolean;
  count: number;
  data: IncidentData[];
}

export interface IncidentActionResponse {
  success: boolean;
  message: string;
  data?: IncidentData;
}

export interface OcrStreamResponse {
  success: boolean;
  count: number;
  data: OCRRecord[];
}

export interface OcrIngestPayload {
  source: string;
  headline: string;
  headlineEn?: string;
  headlineMr?: string;
  district: string;
  sentiment: string;
}

export interface OcrIngestResponse {
  success: boolean;
  data: OCRRecord;
}

export interface CopilotMemoryItem {
  id: string;
  memory: string;
}

export interface CopilotMemoryResponse {
  preferences?: CopilotMemoryItem[];
}

export interface WebAuthnCredentialRecord {
  id: string;
  device_name?: string;
  label?: string;
  created_at?: string;
}

export interface WebAuthnCredentialsResponse {
  credentials: WebAuthnCredentialRecord[];
}

export interface NewsApiResponse {
  success: boolean;
  total: number;
  page: number;
  limit: number;
  totalPages: number;
  data: NewsQueueItem[];
  source?: string;
}

export type DailyOperationsReport = typeof KONKAN_DAILY_OPERATIONS_REPORT;

export interface DailyReportApiResponse {
  success: boolean;
  data: DailyOperationsReport;
  source?: string;
}

export const authService = {
  login(payload: LoginRequestPayload) {
    return postJson<LoginResponse>(API_ENDPOINTS.auth.login, payload);
  },

  logout() {
    return postJson<{ success: boolean }>(API_ENDPOINTS.auth.logout);
  },

  me(token?: string | null) {
    return getJson<AuthMeResponse>(API_ENDPOINTS.auth.me, { token });
  },
};

export const dashboardService = {
  getOverview(filters?: { role?: UserRole; district?: string | null; division?: string }) {
    return getJson<OverviewApiResponse>(API_ENDPOINTS.dashboard.overview, {
      query: {
        role: filters?.role,
        district: filters?.district && filters.district !== 'All' ? filters.district : undefined,
        division: filters?.division,
      },
    });
  },

  getDistricts(filters?: {
    division?: string;
    search?: string;
    role?: UserRole;
    district?: string | null;
  }) {
    return getJson<DistrictsApiResponse>(API_ENDPOINTS.dashboard.districts, {
      query: {
        division: filters?.division,
        search: filters?.search,
        role: filters?.role,
        district: filters?.district && filters.district !== 'All' ? filters.district : undefined,
      },
    });
  },

  getDistrictPointsLost() {
    return getJson<DistrictPointsLostResponse>(API_ENDPOINTS.dashboard.districtPointsLost);
  },

  getOcrStream(filters?: { sentiment?: string }) {
    return getJson<OcrStreamResponse>(API_ENDPOINTS.ocr.stream, {
      query: {
        sentiment: filters?.sentiment,
      },
    });
  },

  ingestOcrAlert(payload: OcrIngestPayload) {
    return postJson<OcrIngestResponse>(API_ENDPOINTS.ocr.stream, payload);
  },
};

export const crisisService = {
  getIncidents(filters?: { severity?: string; status?: string; role?: UserRole; district?: string | null }) {
    return getJson<IncidentsApiResponse>(API_ENDPOINTS.crisis.incidents, {
      query: {
        severity: filters?.severity,
        status: filters?.status,
        role: filters?.role,
        district: filters?.district && filters.district !== 'All' ? filters.district : undefined,
      },
    });
  },

  executeAction(
    incidentId: string,
    payload: { action: string; username?: string; role?: UserRole }
  ) {
    return postJson<IncidentActionResponse>(API_ENDPOINTS.crisis.action(incidentId), payload);
  },
};

export const copilotService = {
  getMemory(token?: string | null) {
    return getJson<CopilotMemoryResponse>(API_ENDPOINTS.v1.copilot.memory, { token });
  },

  clearMemory(token?: string | null) {
    return deleteJson<{ status?: string }>(API_ENDPOINTS.v1.copilot.memory, { token });
  },

  queryStream(payload: { query: string; district_code?: string }, token?: string | null, signal?: AbortSignal) {
    return apiFetchRaw(API_ENDPOINTS.v1.copilot.query, {
      method: 'POST',
      headers: { Accept: 'text/event-stream' },
      token,
      body: payload,
      signal,
    });
  },

  submitFeedback(
    payload: {
      run_id: string;
      rating: 'thumbs_up' | 'thumbs_down';
    },
    token?: string | null
  ) {
    return postJson<{ status?: string }>(API_ENDPOINTS.v1.copilot.feedback, payload, { token });
  },
};

export const mediaService = {
  getTicker(timeoutMs = 3500) {
    return getJson<{ status?: string; is_live?: boolean; items?: TickerItemData[]; source?: string }>(
      API_ENDPOINTS.v1.ticker,
      { cache: 'no-store', timeoutMs }
    );
  },

  getHoardings() {
    return getJson<{ status?: string; total_hoardings?: number; hoardings?: SchemeHoardingData[]; provenance?: string }>(
      API_ENDPOINTS.v1.hoardings
    );
  },

  getDistrictPositions(code: string) {
    return getJson<{ status: string; district_code: string; total_positions: number; positions: DistrictPositionData[]; provenance: string }>(
      API_ENDPOINTS.v1.districtSection(code, 'positions')
    );
  },

  getDistrictHoardings(code: string) {
    return getJson<{ status: string; district_code: string; total_hoardings: number; hoardings: SchemeHoardingData[]; provenance: string }>(
      API_ENDPOINTS.v1.districtSection(code, 'hoardings')
    );
  },

  getDistrictClippings(code: string) {
    return getJson<{ status: string; district_code: string; total_clippings: number; clippings: ClippingData[]; provenance: string }>(
      API_ENDPOINTS.v1.districtSection(code, 'clippings')
    );
  },

  getDistrictSocial(code: string) {
    return getJson<{ status: string; district_code: string; total_social_posts: number; social_posts: SocialPostData[]; provenance: string }>(
      API_ENDPOINTS.v1.districtSection(code, 'social')
    );
  },

  getDistrictTv(code: string) {
    return getJson<{ status: string; district_code: string; total_tv_clips: number; tv_clips: TvClipData[]; provenance: string }>(
      API_ENDPOINTS.v1.districtSection(code, 'tv')
    );
  },

  getSourceDetail(type: string, id: string) {
    return getJson<SourceDetailData>(API_ENDPOINTS.v1.sourceDetail(type, id));
  },

  getTranscriptionStreamUrl(channel = 'tv_marathi_live') {
    return buildPublicApiUrl(API_ENDPOINTS.v1.transcriptionStream, { channel });
  },
};

export const webauthnService = {
  getRegisterOptions(payload: { username: string; display_name: string }) {
    return postJson<{ options: PublicKeyCredentialCreationOptionsJSON | null; challenge_token?: string }>(
      API_ENDPOINTS.v1.webauthn.registerOptions,
      payload
    );
  },

  verifyRegistration(payload: { credential: unknown; challenge_token?: string; label?: string }) {
    return postJson<{ credential_id?: string; status?: string }>(
      API_ENDPOINTS.v1.webauthn.verifyRegistration,
      payload
    );
  },

  getLoginOptions(payload: { username: string }) {
    return postJson<{ options: PublicKeyCredentialRequestOptionsJSON | null; challenge_token?: string; has_registered_credentials?: boolean }>(
      API_ENDPOINTS.v1.webauthn.loginOptions,
      payload
    );
  },

  verifyLogin(payload: { credential: unknown; challenge_token?: string; username: string }) {
    return postJson<{ access_token: string; user: AuthUser; message?: string }>(
      API_ENDPOINTS.v1.webauthn.verifyLogin,
      payload
    );
  },

  listCredentials(username: string) {
    return getJson<WebAuthnCredentialsResponse>(API_ENDPOINTS.v1.webauthn.credentials, {
      query: { username },
    });
  },

  deleteCredential(credentialId: string) {
    return deleteJson<Record<string, unknown>>(API_ENDPOINTS.v1.webauthn.deleteCredential(credentialId));
  },
};

export const newsService = {
  list(filters?: {
    district?: string;
    sentiment?: string;
    channel?: string;
    verification?: string;
    search?: string;
    limit?: number;
    page?: number;
  }) {
    return getJson<NewsApiResponse>(API_ENDPOINTS.news.list, {
      query: {
        district: filters?.district,
        sentiment: filters?.sentiment,
        channel: filters?.channel,
        verification: filters?.verification,
        search: filters?.search,
        limit: filters?.limit,
        page: filters?.page,
      },
    });
  },

  ingest(payload: Partial<NewsQueueItem>) {
    return postJson<{ success: boolean; message: string; data: NewsQueueItem }>(
      API_ENDPOINTS.news.list,
      payload
    );
  },
};

export const reportsService = {
  getDailyReport() {
    return getJson<DailyReportApiResponse>(API_ENDPOINTS.departments.dailyReport);
  },
};

export interface PublicKeyCredentialCreationOptionsJSON {
  rp: PublicKeyCredentialRpEntity;
  user: {
    id: string;
    name: string;
    displayName: string;
  };
  challenge: string;
  pubKeyCredParams: PublicKeyCredentialParameters[];
  timeout?: number;
  attestation?: AttestationConveyancePreference;
  authenticatorSelection?: AuthenticatorSelectionCriteria;
  excludeCredentials?: Array<{
    id: string;
    type: PublicKeyCredentialType;
    transports?: AuthenticatorTransport[];
  }>;
}

export interface PublicKeyCredentialRequestOptionsJSON {
  challenge: string;
  timeout?: number;
  rpId?: string;
  userVerification?: UserVerificationRequirement;
  allowCredentials?: Array<{
    id: string;
    type: PublicKeyCredentialType;
    transports?: AuthenticatorTransport[];
  }>;
}
