// Shared API request/response contracts (no '@/' aliases so Node strip-types tests can import directly).

import type {
  AuthUser,
  DistrictData,
  IncidentData,
  OCRRecord,
  TickerItemData,
  SourceDetailData,
} from './dashboard.ts';

export interface ApiEnvelope<T> {
  success: boolean;
  data: T;
  message?: string;
  count?: number;
  source?: 'live_backend' | 'demo_fallback';
}

export interface ApiErrorPayload {
  detail?: string;
  message?: string;
  error?: string;
  status?: string;
}

export interface OverviewMetricCard {
  value: number | string;
  unit?: string;
  targetText: string;
  trendDirection: 'up' | 'down';
  trendValue: string;
  positiveTrend: boolean;
}

export interface OverviewMetricsResponse {
  scopeName: string;
  scopeType: string;
  totalReleases: OverviewMetricCard;
  avgTAT: OverviewMetricCard & { value: number; unit: string };
  sentimentIndex: OverviewMetricCard & { value: string };
  misinformationTickets: OverviewMetricCard & { value: number; unit: string };
}

export interface AuthLoginPayload {
  username: string;
  pin: string;
}

export interface AuthLoginResponse {
  success: boolean;
  message?: string;
  token?: string;
  ttlHours?: number;
  expiresIn?: number;
  user?: AuthUser;
}

export interface AuthMeResponse {
  authenticated: boolean;
  user?: AuthUser;
}

export interface IncidentActionPayload {
  action: 'authorize' | 'issue_advisory' | 'request_edits';
  username?: string;
  role?: string;
}

export interface IncidentActionResponse {
  success: boolean;
  message: string;
  data?: IncidentData;
}

export interface OcrCreatePayload {
  source: string;
  headline: string;
  headlineEn?: string;
  headlineMr?: string;
  district: string;
  sentiment: 'Positive' | 'Neutral' | 'Negative';
}

export interface TickerResponse {
  status: string;
  total_items: number;
  is_live: boolean;
  provenance: string;
  items: TickerItemData[];
}

export interface PointsLostItem {
  district: string;
  districtMr: string;
  volumeLost: number;
  speedLost: number;
  sentimentLost: number;
  crisisLost: number;
  totalLost: number;
  totalScore: number;
}

export interface CopilotMemoryResponse {
  preferences: Array<{ id: string; memory: string }>;
}

export interface CopilotFeedbackPayload {
  run_id: string;
  rating: 'thumbs_up' | 'thumbs_down';
}

export type DistrictsListResponse = ApiEnvelope<DistrictData[]>;
export type IncidentsListResponse = ApiEnvelope<IncidentData[]>;
export type OcrStreamResponse = ApiEnvelope<OCRRecord[]>;
export type SourceDetailResponse = SourceDetailData;

export interface WebAuthnCredentialRecord {
  id: string;
  label?: string;
  created_at?: string;
  last_used_at?: string;
}

export interface WebAuthnRegisterOptionsResponse {
  options: {
    rp: PublicKeyCredentialRpEntity;
    user: { id: string; name: string; displayName: string };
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
  };
  challenge_token: string;
}

export interface WebAuthnLoginOptionsResponse {
  options: {
    challenge: string;
    timeout?: number;
    rpId?: string;
    userVerification?: UserVerificationRequirement;
    allowCredentials?: Array<{
      id: string;
      type: PublicKeyCredentialType;
      transports?: AuthenticatorTransport[];
    }>;
  };
  challenge_token: string;
  has_registered_credentials?: boolean;
}

export interface WebAuthnVerifyLoginResponse {
  access_token: string;
  user: AuthUser;
  message?: string;
}
