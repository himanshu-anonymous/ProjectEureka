import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { verifyAuthToken } from '@/lib/jwt';

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  const token = request.cookies.get('maha_auth_token')?.value;
  const signedIn = Boolean(token) && (await verifyAuthToken(token as string)).valid;

  if (pathname === '/login') {
    return signedIn ? NextResponse.redirect(new URL('/', request.url)) : NextResponse.next();
  }
  if (!signedIn) {
    return NextResponse.redirect(new URL('/login', request.url));
  }

  return NextResponse.next();
}

export const config = {
  // Pages only: API routes answer 401 themselves, and files need no session.
  matcher: ['/((?!api|_next|.*\\..*).*)'],
};
