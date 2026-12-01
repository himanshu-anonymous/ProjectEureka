/**
 * Centralized API endpoint definitions and environment-driven base URL resolvers.
 *
 * Browser/client code uses Next.js same-origin `/api/*` BFF endpoints by default,
 * or prefixes with `NEXT_PUBLIC_API_BASE_URL` when configured.
 * Server-side route handlers resolve the FastAPI backend URL via `BACKEND_URL`
 * or `FASTAPI_BACKEND_URL`.
 */

export const DEFAULT_LOCAL_BACKEND_URL = 'http://127.0.0.1:8000';

/**
 * Resolves the optional public API base URL configured for client requests.
 * Returns an empty string for same-origin requests against Next.js `/api/*`.
 */
export function getPublicApiBaseUrl(): string {
  const raw = (process.env.NEXT_PUBLIC_API_BASE_URL || '').trim();
  if (!raw) return '';
  return raw.replace(/\/+$/, '');
}

/**
 * Builds a complete request URL for client-side API calls, attaching optional query parameters.
 */
export function buildPublicApiUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>
): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const base = getPublicApiBaseUrl();
  const baseWithPath = base ? `${base}${normalizedPath}` : normalizedPath;

  if (!query) return baseWithPath;

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && String(value) !== '') {
      params.set(key, String(value));
    }
  }
  const qs = params.toString();
  if (!qs) return baseWithPath;
  return baseWithPath.includes('?') ? `${baseWithPath}&${qs}` : `${baseWithPath}?${qs}`;
}

/**
 * Resolves the internal FastAPI backend URL at server request runtime.
 * Prioritizes `BACKEND_URL`, then `FASTAPI_BACKEND_URL`, falling back to `DEFAULT_LOCAL_BACKEND_URL`.
 */
export function getBackendBaseUrl(): string {
  if (typeof window !== 'undefined') {
    return getPublicApiBaseUrl() || window.location.origin;
  }

  let url = (process.env.BACKEND_URL || process.env.FASTAPI_BACKEND_URL || DEFAULT_LOCAL_BACKEND_URL).trim();
  if (url && !url.startsWith('http://') && !url.startsWith('https://')) {
    url = `https://${url}`;
  }
  return url.replace(/\/+$/, '');
}

/**
 * Checks whether an explicit external FastAPI backend URL has been configured on the server.
 */
export function hasConfiguredBackendUrl(): boolean {
  return Boolean((process.env.BACKEND_URL || process.env.FASTAPI_BACKEND_URL || '').trim());
}

/**
 * Builds a full `URL` pointing at the upstream FastAPI backend service.
 */
export function getBackendEndpoint(endpointPath: string): URL {
  const base = getBackendBaseUrl() || DEFAULT_LOCAL_BACKEND_URL;
  const cleanPath = endpointPath.startsWith('/') ? endpointPath.slice(1) : endpointPath;
  try {
    return new URL(cleanPath, base.endsWith('/') ? base : `${base}/`);
  } catch {
    return new URL(`${DEFAULT_LOCAL_BACKEND_URL}/${cleanPath}`);
  }
}

/**
 * Builds a string URL pointing at the upstream FastAPI backend service.
 */
export function buildBackendUrl(endpointPath: string): string {
  return getBackendEndpoint(endpointPath).toString();
}

/**
 * Frontend Next.js API Route Handler endpoints consumed by UI components & stores.
 */
export const API_ENDPOINTS = {
  auth: {
    login: '/api/auth/login',
    logout: '/api/auth/logout',
    me: '/api/auth/me',
  },
  dashboard: {
    overview: '/api/dashboard/overview',
    districts: '/api/districts',
    districtPointsLost: '/api/districts/points-lost',
  },
  crisis: {
    incidents: '/api/crisis/incidents',
    action: (incidentId: string) => `/api/crisis/incidents/${encodeURIComponent(incidentId)}/action`,
  },
  ocr: {
    stream: '/api/ocr/stream',
  },
  news: {
    list: '/api/news',
  },
  departments: {
    dailyReport: '/api/departments/daily-report',
  },
  v1: {
    ticker: '/api/v1/ticker',
    transcriptionStream: '/api/v1/transcription/stream',
    hoardings: '/api/v1/hoardings',
    districtSection: (code: string, section: 'positions' | 'hoardings' | 'clippings' | 'social' | 'tv') =>
      `/api/v1/districts/${encodeURIComponent(code)}/${section}`,
    sourceDetail: (type: string, id: string) =>
      `/api/v1/sources/${encodeURIComponent(type)}/${encodeURIComponent(id)}`,
    copilot: {
      query: '/api/v1/copilot/query',
      memory: '/api/v1/copilot/memory',
      feedback: '/api/v1/copilot/feedback',
    },
    webauthn: {
      registerOptions: '/api/v1/auth/webauthn/register-options',
      verifyRegistration: '/api/v1/auth/webauthn/verify-registration',
      loginOptions: '/api/v1/auth/webauthn/login-options',
      verifyLogin: '/api/v1/auth/webauthn/verify-login',
      credentials: '/api/v1/auth/webauthn/credentials',
      deleteCredential: (credentialId: string) =>
        `/api/v1/auth/webauthn/credentials/${encodeURIComponent(credentialId)}`,
    },
  },
} as const;

/**
 * Upstream FastAPI service paths consumed exclusively by server-side Next.js route handlers.
 */
export const BACKEND_ENDPOINTS = {
  authToken: '/api/v1/auth/token',
  districtPerformance: '/api/v1/reports/district-performance',
  hermesPipelines: '/api/v1/hermes/dm-pipelines',
  hermesPipelineAction: (incidentId: string) =>
    `/api/v1/hermes/dm-pipelines/${encodeURIComponent(incidentId)}/action`,
  ticker: '/api/v1/ticker',
  hoardings: '/api/v1/hoardings',
  districtSection: (districtCode: string, section: 'positions' | 'hoardings' | 'clippings' | 'social' | 'tv') =>
    `/api/v1/districts/${encodeURIComponent(districtCode)}/${section}`,
  sourceDetail: (sourceType: string, sourceId: string) =>
    `/api/v1/sources/${encodeURIComponent(sourceType)}/${encodeURIComponent(sourceId)}`,
  transcriptionStream: (channel: string) =>
    `/api/v1/transcription/stream?channel=${encodeURIComponent(channel)}`,
  webauthn: (actionPath: string, search = '') =>
    `/api/v1/auth/webauthn/${actionPath}${search}`,
  copilot: (actionPath: string, search = '') =>
    `/api/v1/copilot/${actionPath}${search}`,
} as const;

