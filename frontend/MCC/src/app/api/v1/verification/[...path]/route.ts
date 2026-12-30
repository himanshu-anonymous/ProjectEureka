import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const MAX_UPLOAD_BYTES = 11 * 1024 * 1024;

/** Passes verification desk requests to FastAPI with the signed-in officer's token. */
async function forward(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) return NextResponse.json({ detail: 'Please sign in.' }, { status: 401 });
  if (Number(request.headers.get('content-length') || 0) > MAX_UPLOAD_BYTES) {
    return NextResponse.json({ detail: 'The file is larger than 10 MB.' }, { status: 413 });
  }

  const { path } = await context.params;
  const target = getBackendEndpoint(`/api/v1/verification/${path.map(encodeURIComponent).join('/')}`);
  target.search = request.nextUrl.search;
  const contentType = request.headers.get('content-type');
  try {
    const response = await fetch(target, {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, ...(contentType ? { 'Content-Type': contentType } : {}) },
      body: request.method === 'POST' ? await request.arrayBuffer() : undefined,
      cache: 'no-store',
      signal: AbortSignal.timeout(90_000),
    });
    const headers = new Headers({ 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store' });
    for (const name of ['content-type', 'content-disposition']) {
      const value = response.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(response.status === 204 ? null : response.body, { status: response.status, headers });
  } catch {
    return NextResponse.json({ detail: 'The verification service is unavailable.' }, { status: 503 });
  }
}

export { forward as GET, forward as POST, forward as DELETE };
