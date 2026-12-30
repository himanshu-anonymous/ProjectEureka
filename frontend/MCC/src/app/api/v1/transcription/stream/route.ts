import { NextRequest } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getBackendEndpoint } from '@/lib/backendClient';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) {
    return new Response('Please sign in.', { status: 401 });
  }

  const channel = request.nextUrl.searchParams.get('channel') || 'tv_marathi_live';
  const targetUrl = getBackendEndpoint(`/api/v1/transcription/stream?channel=${encodeURIComponent(channel)}`);

  try {
    const backendRes = await fetch(targetUrl.toString(), {
      headers: {
        Accept: 'text/event-stream',
        Authorization: `Bearer ${token}`,
      },
      cache: 'no-store',
    });

    if (!backendRes.ok || !backendRes.body) {
      const status = [401, 403].includes(backendRes.status) ? backendRes.status : 502;
      return new Response('Failed to connect to transcription stream', { status });
    }

    return new Response(backendRes.body as any, {
      headers: {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache, no-transform',
        Connection: 'keep-alive',
      },
    });
  } catch {
    return new Response('Failed to connect to transcription stream', { status: 502 });
  }
}
