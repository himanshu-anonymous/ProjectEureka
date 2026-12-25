import { NextRequest } from 'next/server';
import { SignJWT, jwtVerify } from 'jose';
import { getBackendEndpoint, lookupDistrictMeta } from '@/lib/backendClient';
import { encodeSecret, verifyAuthToken } from '@/lib/jwt';

export interface BackendOfficerIdentity {
  username: string;
  role: string;
  district_code: string | null;
  division: string | null;
}

const BACKEND_ROLE_MAP: Record<string, string> = {
  dg_admin: 'DG State Admin',
  director_konkan: 'Division Head',
  collector: 'District Collector',
  dio_desk: 'DIO Desk',
};

export function getFastApiJwtKey(): Uint8Array {
  return encodeSecret(
    process.env.FASTAPI_JWT_SECRET || process.env.JWT_SECRET_KEY,
    'FASTAPI_JWT_SECRET',
    'dgipr_maha_command_center_secret_2026_key'
  );
}

function buildBackendIdentity(user: Record<string, unknown>): BackendOfficerIdentity {
  const rawRole = String(user.role || 'dio_desk');
  const role = BACKEND_ROLE_MAP[rawRole] || rawRole;
  const rawDistrict = typeof user.district === 'string' ? user.district.trim() : '';
  const rawDivision = typeof user.division === 'string' ? user.division.trim() : '';

  let districtCode: string | null = null;
  if (/^MH-\d{2}$/i.test(rawDistrict)) {
    districtCode = rawDistrict.toUpperCase();
  } else if (
    rawDistrict &&
    rawDistrict.toLowerCase() !== 'all' &&
    rawDistrict.toLowerCase() !== 'active districts'
  ) {
    const meta = lookupDistrictMeta(rawDistrict);
    if (meta.code !== 'MH-00') {
      districtCode = meta.code;
    }
  }

  let division: string | null = null;
  if (rawDivision && rawDivision.toLowerCase() !== 'all maharashtra') {
    division = rawDivision;
  } else if (role === 'Division Head') {
    division = 'Konkan';
  }

  return {
    username: String(user.username || 'officer'),
    role,
    district_code: districtCode,
    division,
  };
}

async function signFastApiJwt(officer: BackendOfficerIdentity): Promise<string> {
  return await new SignJWT({
    sub: officer.username,
    role: officer.role,
    district_code: officer.district_code,
    division: officer.division,
  })
    .setProtectedHeader({ alg: 'HS256' })
    .setIssuedAt()
    .setExpirationTime('8h')
    .sign(getFastApiJwtKey());
}

/**
 * Resolves a FastAPI-compatible Bearer token and officer identity from an MCC request.
 * Never falls back to an admin identity when unauthenticated.
 */
export async function resolveFastApiAuth(
  request: NextRequest
): Promise<{ token: string | null; officer: BackendOfficerIdentity | null }> {
  const backendCookie = request.cookies.get('maha_backend_token')?.value;
  if (backendCookie) {
    try {
      const { payload } = await jwtVerify(backendCookie, getFastApiJwtKey());
      if (payload?.sub && payload?.role) {
        return {
          token: backendCookie,
          officer: {
            username: String(payload.sub),
            role: String(payload.role),
            district_code: payload.district_code ? String(payload.district_code) : null,
            division: payload.division ? String(payload.division) : null,
          },
        };
      }
    } catch {}
  }

  const authHeader = request.headers.get('authorization') || request.headers.get('Authorization');
  const bearerToken = authHeader?.startsWith('Bearer ') ? authHeader.slice(7).trim() : null;
  const sessionToken = bearerToken || request.cookies.get('maha_auth_token')?.value || null;

  if (!sessionToken) {
    return { token: null, officer: null };
  }

  // First try verifying as an MCC session JWT.
  const verified = await verifyAuthToken(sessionToken);
  if (verified.valid && verified.payload?.user) {
    const officer = buildBackendIdentity(verified.payload.user as unknown as Record<string, unknown>);
    const token = await signFastApiJwt(officer);
    return { token, officer };
  }

  // Otherwise check if caller passed a FastAPI JWT directly.
  try {
    const { payload } = await jwtVerify(sessionToken, getFastApiJwtKey());
    if (payload?.sub && payload?.role) {
      return {
        token: sessionToken,
        officer: {
          username: String(payload.sub),
          role: String(payload.role),
          district_code: payload.district_code ? String(payload.district_code) : null,
          division: payload.division ? String(payload.division) : null,
        },
      };
    }
  } catch {}

  return { token: null, officer: null };
}

export async function fetchFastApiJson(
  path: string,
  options: {
    method?: 'GET' | 'POST';
    token: string;
    body?: string;
    timeoutMs?: number;
  }
): Promise<{ ok: boolean; status: number; data: any; unreachable?: boolean }> {
  const endpoint = getBackendEndpoint(path);
  try {
    const res = await fetch(endpoint.toString(), {
      method: options.method || 'GET',
      headers: {
        Accept: 'application/json',
        Authorization: `Bearer ${options.token}`,
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      },
      ...(options.body ? { body: options.body } : {}),
      cache: 'no-store',
      signal: AbortSignal.timeout(options.timeoutMs ?? 4500),
    });

    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  } catch (err: any) {
    return {
      ok: false,
      status: 503,
      unreachable: true,
      data: { detail: err?.message || 'FastAPI backend unreachable' },
    };
  }
}
