import { NextRequest, NextResponse } from 'next/server';
import { KONKAN_DAILY_OPERATIONS_REPORT } from '@/lib/serverData';
import { extractProxiedPayload, tryProxyToConfiguredBackend } from '@/lib/backendAuth';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const proxied = await tryProxyToConfiguredBackend(
    request,
    '/api/departments/daily-report'
  );
  const proxiedData = extractProxiedPayload(proxied);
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
    data: KONKAN_DAILY_OPERATIONS_REPORT,
  });
}
