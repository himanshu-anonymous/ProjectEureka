import type { NextRequest } from 'next/server';
import { verifyAuthToken } from '@/lib/jwt';
import type { AuthUser } from '@/types/dashboard';

/** Returns the officer from a verified session token, or null when there is none. */
export async function getSessionUser(request: NextRequest): Promise<AuthUser | null> {
  const header = request.headers.get('authorization');
  const token = request.cookies.get('maha_auth_token')?.value || (header?.startsWith('Bearer ') ? header.slice(7) : '');
  const { valid, payload } = await verifyAuthToken(token);
  return valid && payload?.user ? payload.user : null;
}
