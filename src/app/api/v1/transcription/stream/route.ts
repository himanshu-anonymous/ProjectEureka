import { NextRequest } from 'next/server';
import { BACKEND_ENDPOINTS, getBackendEndpoint } from '@/services/endpoints';
import { resolveBackendToken, shouldAttemptBackendRequest } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  if (!shouldAttemptBackendRequest(request.nextUrl?.origin)) {
    return new Response('Transcription service requires an active backend URL.', { status: 503 });
  }

  const channel = request.nextUrl.searchParams.get('channel') || 'tv_marathi_live';
  const targetUrl = getBackendEndpoint(BACKEND_ENDPOINTS.transcriptionStream(channel));

  try {
    const token = await resolveBackendToken(request);
    const headers: Record<string, string> = {
      Accept: 'text/event-stream',
    };
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const backendRes = await fetch(targetUrl.toString(), {
      headers,
      cache: 'no-store',
    });

    if (!backendRes.ok || !backendRes.body) {
      return new Response('Failed to connect to transcription stream', { status: 502 });
    }

    return new Response(backendRes.body, {
      headers: {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache, no-transform',
        Connection: 'keep-alive',
      },
    });
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : 'Unknown error';
    return new Response(`Transcription proxy error: ${message}`, { status: 502 });
  }
}
