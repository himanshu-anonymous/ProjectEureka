import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Recent news and releases for the signed-in officer's area. */
export async function GET(request: NextRequest) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) return NextResponse.json({ detail: 'Please sign in.' }, { status: 401 });
  try {
    const response = await fetch(getBackendEndpoint('/api/v1/activity'), {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(20_000),
    });
    return NextResponse.json(await response.json(), { status: response.status, headers: { 'Cache-Control': 'private, no-store' } });
  } catch {
    return NextResponse.json({ detail: 'Recent records are unavailable.' }, { status: 503 });
  }
}
