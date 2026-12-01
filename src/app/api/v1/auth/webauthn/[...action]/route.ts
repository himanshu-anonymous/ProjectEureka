import { NextRequest, NextResponse } from 'next/server';
import { getBackendEndpoint, BACKEND_ENDPOINTS } from '@/services/endpoints';
import { resolveBackendToken, shouldAttemptBackendRequest } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

async function proxyRequest(
  request: NextRequest,
  context: { params?: Promise<{ action?: string[] }> | { action?: string[] } }
) {
  if (!shouldAttemptBackendRequest(request.nextUrl?.origin)) {
    return NextResponse.json(
      { detail: 'Biometric authentication service requires a configured BACKEND_URL.', registered: false, credentials: [] },
      { status: 503 }
    );
  }

  try {
    const rawParams = context?.params;
    const resolvedParams =
      rawParams && typeof rawParams === 'object' && 'then' in rawParams
        ? await rawParams
        : rawParams || {};
    const actionPath = Array.isArray(resolvedParams?.action)
      ? resolvedParams.action.join('/')
      : '';

    const search = request.nextUrl?.search || '';
    const targetUrl = getBackendEndpoint(BACKEND_ENDPOINTS.webauthn(actionPath, search));

    const headers: Record<string, string> = {
      Accept: 'application/json',
    };

    const authHeader = request.headers.get('authorization');
    if (authHeader) {
      headers['Authorization'] = authHeader;
    } else {
      const token = await resolveBackendToken(request);
      if (token) headers['Authorization'] = `Bearer ${token}`;
    }

    let body: string | undefined;
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      headers['Content-Type'] = 'application/json';
      try {
        body = await request.text();
      } catch {}
    }

    const res = await fetch(targetUrl.toString(), {
      method: request.method,
      headers,
      body,
      signal: AbortSignal.timeout(5000),
    });

    const data = await res.json().catch(() => ({}));
    return NextResponse.json(data, { status: res.status });
  } catch (err: unknown) {
    const detail =
      err instanceof Error && err.message
        ? `Biometric authentication service unavailable: ${err.message}`
        : 'Biometric authentication service unavailable — backend access required.';
    return NextResponse.json({ detail, registered: false, credentials: [] }, { status: 503 });
  }
}

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ action: string[] }> }
) {
  return proxyRequest(request, context);
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ action: string[] }> }
) {
  return proxyRequest(request, context);
}

export async function DELETE(
  request: NextRequest,
  context: { params: Promise<{ action: string[] }> }
) {
  return proxyRequest(request, context);
}
