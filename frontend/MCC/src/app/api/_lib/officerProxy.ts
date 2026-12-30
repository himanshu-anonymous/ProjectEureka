import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

/** Passes a read request to FastAPI with the signed-in officer's token. */
export async function readForOfficer(request: NextRequest, path: string, unavailable: string) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) return NextResponse.json({ detail: 'Please sign in.' }, { status: 401 });
  try {
    const response = await fetch(getBackendEndpoint(path), {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(20_000),
    });
    return NextResponse.json(await response.json(), { status: response.status, headers: { 'Cache-Control': 'private, no-store' } });
  } catch {
    return NextResponse.json({ detail: unavailable }, { status: 503 });
  }
}
