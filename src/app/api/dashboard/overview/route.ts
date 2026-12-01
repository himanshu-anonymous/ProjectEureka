import { NextRequest, NextResponse } from 'next/server';
import { getLiveOverviewMetrics } from '@/lib/backendClient';
import {
  extractProxiedPayload,
  resolveBackendToken,
  tryProxyToConfiguredBackend,
} from '@/lib/backendAuth';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const search = request.nextUrl?.search || '';
  const proxied = await tryProxyToConfiguredBackend(
    request,
    `/api/dashboard/overview${search}`
  );
  const proxiedData = extractProxiedPayload(proxied);
  if (proxiedData) {
    return NextResponse.json({
      success: true,
      source: 'live_backend',
      data: proxiedData,
    });
  }

  const searchParams = request.nextUrl.searchParams;
  const role = searchParams.get('role') || undefined;
  const district = searchParams.get('district') || undefined;
  const division = searchParams.get('division') || undefined;

  const token = await resolveBackendToken(request);
  const result = await getLiveOverviewMetrics(role, district, division, token || undefined);
  return NextResponse.json({
    success: true,
    source: result.source,
    data: result.data,
  });
}
