import { NextRequest, NextResponse } from 'next/server';
import { POINTS_LOST_DATA } from '@/data/pointsLostData';
import { extractProxiedList, extractProxiedPayload, tryProxyToConfiguredBackend } from '@/lib/backendAuth';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const proxied = await tryProxyToConfiguredBackend(
    request,
    '/api/districts/points-lost'
  );
  const proxiedData =
    extractProxiedList(proxied, 'districts', 'pointsLost') ?? extractProxiedPayload(proxied);
  if (proxiedData) {
    return NextResponse.json({
      success: true,
      source: 'live_backend',
      data: proxiedData,
    });
  }

  return NextResponse.json({
    success: true,
    source: 'demo_fallback',
    data: POINTS_LOST_DATA,
  });
}
