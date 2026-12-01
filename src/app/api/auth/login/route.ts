import { NextRequest, NextResponse } from 'next/server';
import { MOCK_USERS } from '@/lib/serverData';
import { signAuthToken, JWT_TTL_SECONDS, JWT_TTL_HOURS } from '@/lib/jwt';
import {
  BACKEND_ROLE_MAP,
  createDirectBackendToken,
  resolveDistrictCode,
  tryProxyToConfiguredBackend,
} from '@/lib/backendAuth';
import type { AuthUser } from '@/types/dashboard';

const EMAIL_ALIAS_MAP: Record<string, string> = {
  'director.konkan@maharashtra.gov.in': 'director_konkan',
  'director_konkan@maharashtra.gov.in': 'director_konkan',
  'collector.palghar@maharashtra.gov.in': 'collector_palghar',
  'collector_palghar@maharashtra.gov.in': 'collector_palghar',
  'collector.thane@maharashtra.gov.in': 'collector_thane',
  'collector_thane@maharashtra.gov.in': 'collector_thane',
  'dio.konkan@maharashtra.gov.in': 'operator_konkan',
  'operator_konkan@dgipr.maharashtra.gov.in': 'operator_konkan',
  'operator_konkan@maharashtra.gov.in': 'operator_konkan',
  'dg.gokhale@maharashtra.gov.in': 'admin',
  'kishor.gangurde@maharashtra.gov.in': 'admin',
  'gangurde@maharashtra.gov.in': 'admin',
  'kishor@maharashtra.gov.in': 'admin',
  'kishor': 'admin',
  'gangurde': 'admin',
  'admin@maharashtra.gov.in': 'admin',
  'mh-dgipr-konkan-04': 'operator_konkan',
  'mh-dgipr-dir-01': 'director_konkan',
  'mh-dm-palghar-01': 'collector_palghar',
  'mh-dm-thane-01': 'collector_thane',
  'mh-state-dg-01': 'admin',
};

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();
    const { username, pin } = body;

    if (!username || !pin) {
      return NextResponse.json(
        { success: false, message: 'Username and PIN are required.' },
        { status: 400 }
      );
    }

    // Optional upstream authentication hook when custom backend implements `/api/auth/login`
    let authenticatedUser: AuthUser | null = null;
    const proxiedAuth = await tryProxyToConfiguredBackend<{
      success?: boolean;
      user?: AuthUser;
      token?: string;
    }>(request, '/api/auth/login', { method: 'POST', body: { username, pin } });
    if (proxiedAuth?.success && proxiedAuth.user) {
      authenticatedUser = proxiedAuth.user;
    }

    if (!authenticatedUser) {
      const normalized = String(username).toLowerCase().trim();
      const resolvedUsername = EMAIL_ALIAS_MAP[normalized] || normalized;
      const matched = MOCK_USERS[resolvedUsername] || MOCK_USERS[username];
      if (!matched || matched.pin !== pin) {
        return NextResponse.json(
          { success: false, message: 'Invalid credentials. Please verify your officer ID and PIN.' },
          { status: 401 }
        );
      }
      authenticatedUser = matched.user;
    }

    // Sign cryptographic HMAC-SHA256 JWT token with 12 hours TTL (43,200s)
    const token = await signAuthToken(authenticatedUser, '12h');
    let backendToken: string | null = null;
    try {
      backendToken = await createDirectBackendToken({
        username: authenticatedUser.username,
        role: BACKEND_ROLE_MAP[authenticatedUser.role] || 'DG State Admin',
        district_code: resolveDistrictCode(authenticatedUser.district),
      });
    } catch {}

    const response = NextResponse.json({
      success: true,
      message: 'Authentication successful.',
      token,
      ttlHours: JWT_TTL_HOURS,
      expiresIn: JWT_TTL_SECONDS,
      user: authenticatedUser,
    });

    response.cookies.set('maha_auth_token', token, {
      httpOnly: true,
      path: '/',
      maxAge: JWT_TTL_SECONDS,
      sameSite: 'lax',
      secure: process.env.NODE_ENV === 'production',
    });

    response.cookies.set('maha_auth_user', JSON.stringify(authenticatedUser), {
      httpOnly: false,
      path: '/',
      maxAge: JWT_TTL_SECONDS,
      sameSite: 'lax',
      secure: process.env.NODE_ENV === 'production',
    });

    if (backendToken) {
      response.cookies.set('maha_backend_token', backendToken, {
        httpOnly: true,
        path: '/',
        maxAge: 28800,
        sameSite: 'lax',
        secure: process.env.NODE_ENV === 'production',
      });
    }

    return response;
  } catch (error) {
    return NextResponse.json(
      { success: false, message: 'Server error during authentication.', error: String(error) },
      { status: 500 }
    );
  }
}
