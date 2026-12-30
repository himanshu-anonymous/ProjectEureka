import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

/** Builds a route that passes requests under `base` to FastAPI with the signed-in officer's token. */
export function forwardToApi(base: string) {
  return async (request: NextRequest, context: { params: Promise<{ path?: string[] }> }) => {
    const { token } = await resolveFastApiAuth(request);
    if (!token) return NextResponse.json({ detail: 'Please sign in.' }, { status: 401 });

    const { path = [] } = await context.params;
    try {
      const response = await fetch(getBackendEndpoint([base, ...path.map(encodeURIComponent)].join('/')) + request.nextUrl.search, {
        method: request.method,
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: request.method === 'POST' ? await request.text() : undefined,
        cache: 'no-store',
        signal: AbortSignal.timeout(20_000),
      });
      if (response.status === 204) return new Response(null, { status: 204 });
      return new Response(response.body, {
        status: response.status,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store' },
      });
    } catch {
      return NextResponse.json({ detail: 'This service is unavailable.' }, { status: 503 });
    }
  };
}
