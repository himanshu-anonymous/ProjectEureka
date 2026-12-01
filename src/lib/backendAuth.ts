import { NextRequest } from 'next/server';
import { SignJWT, jwtVerify } from 'jose';
import { verifyAuthToken } from '@/lib/jwt';
import {
  BACKEND_ENDPOINTS,
  getBackendBaseUrl,
  getBackendEndpoint,
  hasConfiguredBackendUrl,
} from '@/services/endpoints';

const FASTAPI_JWT_SECRET =
  process.env.FASTAPI_JWT_SECRET || 'dgipr_maha_command_center_secret_2026_key';
const encodedFastApiSecret = new TextEncoder().encode(FASTAPI_JWT_SECRET);

export const BACKEND_ROLE_MAP: Record<string, string> = {
  dg_admin: 'DG State Admin',
  director_konkan: 'DG State Admin',
  collector: 'District Collector',
  dio_desk: 'DIO Desk',
};

const OFFICER_DISTRICT_CODE_MAP: Record<string, string> = {
  'mumbai city': 'MH-01',
  'mumbai suburban': 'MH-02',
  palghar: 'MH-03',
  thane: 'MH-04',
  raigad: 'MH-05',
  ratnagiri: 'MH-06',
  sindhudurg: 'MH-07',
  kolhapur: 'MH-09',
  sangli: 'MH-10',
  satara: 'MH-11',
  pune: 'MH-12',
  solapur: 'MH-13',
  ahmednagar: 'MH-14',
  ahilyanagar: 'MH-14',
  nashik: 'MH-15',
  dhule: 'MH-16',
  nandurbar: 'MH-17',
  jalgaon: 'MH-18',
  'chhatrapati sambhajinagar': 'MH-19',
  aurangabad: 'MH-19',
  jalna: 'MH-20',
  parbhani: 'MH-21',
  hingoli: 'MH-22',
  beed: 'MH-23',
  latur: 'MH-24',
  nanded: 'MH-25',
  dharashiv: 'MH-26',
  osmanabad: 'MH-26',
  buldhana: 'MH-27',
  akola: 'MH-28',
  washim: 'MH-29',
  amravati: 'MH-30',
  yavatmal: 'MH-31',
  wardha: 'MH-32',
  nagpur: 'MH-33',
  chandrapur: 'MH-34',
  bhandara: 'MH-35',
  gondia: 'MH-36',
  gadchiroli: 'MH-37',
};

export interface BackendOfficerClaims {
  username: string;
  role: string;
  district_code?: string;
}

export function resolveDistrictCode(districtName?: string | null): string {
  if (!districtName || districtName === 'All') return 'MH-01';
  const normalized = districtName.toLowerCase().trim();
  return OFFICER_DISTRICT_CODE_MAP[normalized] || 'MH-01';
}

/**
 * Determines whether a Next.js Route Handler should call an upstream backend.
 * Skips localhost fallback on Vercel when no `BACKEND_URL` is configured, and
 * prevents self-referential loops if `BACKEND_URL` matches the current origin.
 */
export function shouldAttemptBackendRequest(requestOrigin?: string): boolean {
  if (process.env.VERCEL === '1' && !hasConfiguredBackendUrl()) {
    return false;
  }
  if (requestOrigin) {
    try {
      const configuredOrigin = new URL(getBackendBaseUrl()).origin;
      if (configuredOrigin === requestOrigin) {
        return false;
      }
    } catch {}
  }
  return true;
}

/**
 * Mints a short-lived HS256 bearer token compatible with FastAPI / custom backends
 * sharing `FASTAPI_JWT_SECRET`.
 */
export async function createDirectBackendToken(officer: BackendOfficerClaims): Promise<string> {
  return await new SignJWT({
    sub: officer.username,
    role: officer.role,
    district_code: officer.district_code || null,
  })
    .setProtectedHeader({ alg: 'HS256' })
    .setIssuedAt()
    .setExpirationTime('8h')
    .sign(encodedFastApiSecret);
}

export async function verifyDirectBackendToken(token: string): Promise<boolean> {
  try {
    const { payload } = await jwtVerify(token, encodedFastApiSecret);
    return Boolean(payload?.sub && payload?.role);
  } catch {
    return false;
  }
}

/**
 * Extracts authenticated officer metadata from cookies or Authorization Bearer token
 * and maps role & 36-district codes for upstream backend requests.
 */
export async function resolveBackendOfficer(request: NextRequest): Promise<BackendOfficerClaims> {
  const authHeader = request.headers.get('authorization') || request.headers.get('Authorization');
  const bearerToken = authHeader?.startsWith('Bearer ') ? authHeader.slice(7) : null;

  const fallbackOfficer: BackendOfficerClaims = {
    username: 'admin',
    role: 'DG State Admin',
    district_code: 'MH-01',
  };

  const tokenToVerify = bearerToken || request.cookies.get('maha_auth_token')?.value;
  if (tokenToVerify) {
    const verified = await verifyAuthToken(tokenToVerify);
    if (verified.valid && verified.payload?.user) {
      const u = verified.payload.user;
      return {
        username: u.username || 'admin',
        role: BACKEND_ROLE_MAP[u.role] || 'DG State Admin',
        district_code: resolveDistrictCode(u.district),
      };
    }
  }

  const userCookie = request.cookies.get('maha_auth_user')?.value;
  if (userCookie) {
    try {
      const u = JSON.parse(userCookie) as { username?: string; role?: string; district?: string };
      return {
        username: u.username || 'admin',
        role: BACKEND_ROLE_MAP[u.role || ''] || 'DG State Admin',
        district_code: resolveDistrictCode(u.district),
      };
    } catch {}
  }

  return fallbackOfficer;
}

/**
 * Resolves a valid upstream backend JWT token from request cookies, Bearer header,
 * direct HS256 minting, or `/api/v1/auth/token`.
 */
export async function resolveBackendToken(request: NextRequest): Promise<string | null> {
  const authHeader = request.headers.get('authorization') || request.headers.get('Authorization');
  const incomingBearer = authHeader?.startsWith('Bearer ') ? authHeader.slice(7) : null;
  if (incomingBearer && (await verifyDirectBackendToken(incomingBearer))) {
    return incomingBearer;
  }

  const cookieBackendToken = request.cookies.get('maha_backend_token')?.value;
  if (cookieBackendToken && (await verifyDirectBackendToken(cookieBackendToken))) {
    return cookieBackendToken;
  }

  const officer = await resolveBackendOfficer(request);
  try {
    return await createDirectBackendToken(officer);
  } catch {
    if (!shouldAttemptBackendRequest(request.nextUrl?.origin)) {
      return null;
    }
    try {
      const tokenRes = await fetch(getBackendEndpoint(BACKEND_ENDPOINTS.authToken), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(officer),
        signal: AbortSignal.timeout(2500),
      });
      if (tokenRes.ok) {
        const data = await tokenRes.json();
        return data.access_token || null;
      }
    } catch {}
    return null;
  }
}

/**
 * Proxies a JSON request to an explicitly configured custom backend (`BACKEND_URL` or
 * `FASTAPI_BACKEND_URL`) matching the Next.js route contract, returning `null` if
 * unconfigured, self-referential, offline, or unhandled (404/405).
 */
export async function tryProxyToConfiguredBackend<T>(
  request: NextRequest,
  upstreamPathWithQuery: string,
  options: { method?: 'GET' | 'POST'; body?: unknown; timeoutMs?: number } = {}
): Promise<T | null> {
  if (!hasConfiguredBackendUrl() || !shouldAttemptBackendRequest(request.nextUrl?.origin)) {
    return null;
  }

  try {
    const token = await resolveBackendToken(request);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
    const method = options.method || 'GET';
    let body: string | undefined;
    if (method !== 'GET' && options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = typeof options.body === 'string' ? options.body : JSON.stringify(options.body);
    }

    const res = await fetch(getBackendEndpoint(upstreamPathWithQuery).toString(), {
      method,
      headers,
      body,
      cache: 'no-store',
      signal: AbortSignal.timeout(options.timeoutMs ?? 2500),
    });

    if (!res.ok) {
      return null;
    }
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

/**
 * Unwraps a valid proxied backend JSON object whether the upstream wraps it in
 * `{ data: ... }` or returns a flat JSON payload directly. Rejects error envelopes.
 */
export function extractProxiedPayload<T = unknown>(proxied: unknown): T | null {
  if (proxied === null || proxied === undefined) return null;
  if (Array.isArray(proxied)) return proxied as T;
  if (typeof proxied !== 'object') return null;

  const obj = proxied as Record<string, unknown>;
  if (obj.success === false || obj.status === 'error' || obj.error || obj.detail) {
    return null;
  }
  if ('data' in obj && obj.data !== undefined && obj.data !== null) {
    return obj.data as T;
  }
  return proxied as T;
}

/**
 * Unwraps a valid proxied list whether the upstream returns an array directly,
 * `{ data: [...] }`, or `{ [preferredKey]: [...] }`.
 */
export function extractProxiedList<T = unknown>(
  proxied: unknown,
  ...preferredKeys: string[]
): T[] | null {
  if (proxied === null || proxied === undefined) return null;
  if (Array.isArray(proxied)) return proxied as T[];
  if (typeof proxied !== 'object') return null;

  const obj = proxied as Record<string, unknown>;
  if (obj.success === false || obj.status === 'error' || obj.error || obj.detail) {
    return null;
  }
  for (const key of ['data', ...preferredKeys, 'items', 'results']) {
    if (Array.isArray(obj[key])) {
      return obj[key] as T[];
    }
  }
  return null;
}

