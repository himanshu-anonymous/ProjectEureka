import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { verifyAuthToken } from '@/lib/jwt';

export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // Intercept requests to /login for already authenticated sessions
  if (pathname === '/login') {
    const token = request.cookies.get('maha_auth_token')?.value;
    if (token) {
      const verification = await verifyAuthToken(token);
      if (verification.valid) {
        return NextResponse.redirect(new URL('/', request.url));
      }
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/login'],
};
