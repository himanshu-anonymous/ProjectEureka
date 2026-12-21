import type { DistrictPositionData } from '@/types/dashboard';

export class BackendHttpError extends Error {
  status: number;
  body: Record<string, unknown>;

  constructor(status: number, message: string, body?: Record<string, unknown>) {
    super(message);
    this.name = 'BackendHttpError';
    this.status = status;
    this.body = body || { status: 'error', detail: message, message };
  }
}

/**
 * Resolves the internal backend service URL at request runtime.
 * Prioritizes Vercel Service Binding (process.env.BACKEND_URL), then FASTAPI_BACKEND_URL,
 * with 'http://127.0.0.1:8000' as local fallback.
 */
export function getBackendBaseUrl(): string {
  if (typeof window !== 'undefined') {
    return window.location.origin;
  }
  let url = (process.env.BACKEND_URL || process.env.FASTAPI_BACKEND_URL || 'http://127.0.0.1:8000').trim();
  if (url && !url.startsWith('http://') && !url.startsWith('https://')) {
    url = `https://${url}`;
  }
  return url.replace(/\/$/, '');
}

/**
 * Builds a full target URL to the backend service using the bound URL safely.
 */
export function getBackendEndpoint(endpointPath: string): URL {
  const base = getBackendBaseUrl() || 'http://127.0.0.1:8000';
  const cleanPath = endpointPath.startsWith('/') ? endpointPath.slice(1) : endpointPath;
  try {
    return new URL(cleanPath, base.endsWith('/') ? base : base + '/');
  } catch {
    return new URL(`http://127.0.0.1:8000/${cleanPath}`);
  }
}

export async function fetchDistrictSectionOrThrowAuth<T>(
  endpointPath: string,
  token: string | undefined,
  fallback: T
): Promise<T> {
  let res: Response;
  try {
    const endpoint = getBackendEndpoint(endpointPath);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    res = await fetch(endpoint.toString(), {
      cache: 'no-store',
      headers,
    });
  } catch {
    return fallback;
  }

  if (res.status === 401 || res.status === 403) {
    let body: Record<string, unknown> | undefined;
    try {
      const parsed = await res.json();
      if (parsed && typeof parsed === 'object') {
        body = parsed as Record<string, unknown>;
      }
    } catch {}
    const detail =
      (typeof body?.detail === 'string' && body.detail) ||
      (typeof body?.message === 'string' && body.message) ||
      (res.status === 401 ? 'Unauthorized' : 'Forbidden');
    throw new BackendHttpError(res.status, detail, body);
  }

  if (res.ok) {
    return (await res.json()) as T;
  }

  return fallback;
}

export async function getDistrictPositions(
  districtCode: string,
  token?: string
): Promise<{ status: string; district_code: string; total_positions: number; positions: DistrictPositionData[]; provenance: string }> {
  return fetchDistrictSectionOrThrowAuth(`/api/v1/districts/${districtCode}/positions`, token, {
    status: 'success',
    district_code: districtCode,
    total_positions: 0,
    provenance: 'synthetic',
    positions: [],
  });
}

export function mapDistrictSectionError(error: unknown): { status: number; body: Record<string, unknown> } {
  if (error instanceof BackendHttpError) {
    return { status: error.status, body: error.body };
  }
  const maybeStatus = (error as { status?: unknown })?.status;
  const maybeMsg = (error as { message?: unknown })?.message;
  if (typeof maybeStatus === 'number' && (maybeStatus === 401 || maybeStatus === 403)) {
    const msg = typeof maybeMsg === 'string' && maybeMsg ? maybeMsg : maybeStatus === 401 ? 'Unauthorized' : 'Forbidden';
    return {
      status: maybeStatus,
      body: { status: 'error', detail: msg, message: msg },
    };
  }
  return {
    status: 500,
    body: {
      status: 'error',
      message: typeof maybeMsg === 'string' && maybeMsg ? maybeMsg : 'Failed to fetch district section data',
    },
  };
}
