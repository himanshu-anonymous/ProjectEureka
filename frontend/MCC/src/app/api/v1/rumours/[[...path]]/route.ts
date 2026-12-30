import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Passes rumour reports and answers to FastAPI with the signed-in officer's token. */
async function forward(request: NextRequest, context: { params: Promise<{ path?: string[] }> }) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) return NextResponse.json({ detail: 'Please sign in.' }, { status: 401 });

  const { path = [] } = await context.params;
  try {
    const response = await fetch(getBackendEndpoint(['/api/v1/rumours', ...path.map(encodeURIComponent)].join('/')), {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: request.method === 'POST' ? await request.text() : undefined,
      cache: 'no-store',
      signal: AbortSignal.timeout(15_000),
    });
    return new Response(response.body, {
      status: response.status,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store' },
    });
  } catch {
    return NextResponse.json({ detail: 'The rumour service is unavailable.' }, { status: 503 });
  }
}

export { forward as GET, forward as POST };
