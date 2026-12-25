import { NextRequest, NextResponse } from 'next/server';
import { MOCK_USERS } from '@/lib/serverData';
import { signAuthToken, JWT_TTL_SECONDS, JWT_TTL_HOURS } from '@/lib/jwt';
import { checkOfficerPin, clearFailures, isLockedOut, recordFailure } from '@/lib/officerCredentials';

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

    const normalized = String(username).toLowerCase().trim();
    const resolvedUsername = EMAIL_ALIAS_MAP[normalized] || normalized;

    const matched = MOCK_USERS[resolvedUsername] || MOCK_USERS[username];
    // Per account and address: an attacker elsewhere cannot lock an officer out.
    const client = request.headers.get('x-forwarded-for')?.split(',').pop()?.trim() || 'direct';
    const attemptKey = `${resolvedUsername.slice(0, 100)}|${client}`;
    if (isLockedOut(attemptKey)) {
      return NextResponse.json(
        { success: false, message: 'Too many wrong attempts. Try again in 15 minutes.' },
        { status: 429 }
      );
    }
    const pinCheck = checkOfficerPin(matched?.user.username, String(pin));
    if (pinCheck === 'unconfigured') {
      return NextResponse.json(
        { success: false, message: 'Officer sign-in is not configured on this server.' },
        { status: 503 }
      );
    }
    if (!matched || pinCheck !== 'valid') {
      recordFailure(attemptKey);
      return NextResponse.json(
        { success: false, message: 'Invalid credentials. Please verify your officer ID and PIN.' },
        { status: 401 }
      );
    }

    clearFailures(attemptKey);

    // Sign cryptographic HMAC-SHA256 JWT token with 12 hours TTL (43,200s)
    const token = await signAuthToken(matched.user, '12h');

    const response = NextResponse.json({
      success: true,
      message: 'Authentication successful.',
      token,
      ttlHours: JWT_TTL_HOURS,
      expiresIn: JWT_TTL_SECONDS,
      user: matched.user,
    });

    const forwardedProto = request.headers.get('x-forwarded-proto')?.split(',')[0]?.trim().toLowerCase();
    const isHttps = request.nextUrl.protocol === 'https:' || forwardedProto === 'https';

    // Set HTTP-Only JWT Cookie with 12 hours TTL
    response.cookies.set('maha_auth_token', token, {
      httpOnly: true,
      path: '/',
      maxAge: JWT_TTL_SECONDS, // 12 hours (43,200 seconds)
      sameSite: 'lax',
      secure: isHttps,
    });

    // Drop the previous officer's backend token, or this session would act as them.
    response.cookies.delete('maha_backend_token');

    // Client-accessible user metadata cookie synchronized with 12 hours TTL
    response.cookies.set('maha_auth_user', JSON.stringify(matched.user), {
      httpOnly: false,
      path: '/',
      maxAge: JWT_TTL_SECONDS, // 12 hours (43,200 seconds)
      sameSite: 'lax',
      secure: isHttps,
    });

    return response;
  } catch (error) {
    console.error('Officer sign-in failed:', error);
    return NextResponse.json(
      { success: false, message: 'Server error during authentication.' },
      { status: 500 }
    );
  }
}

