import { NextRequest, NextResponse } from 'next/server';
import { getLiveIncidents } from '@/lib/backendClient';
import {
  extractProxiedList,
  resolveBackendToken,
  tryProxyToConfiguredBackend,
} from '@/lib/backendAuth';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const search = request.nextUrl?.search || '';
  const proxied = await tryProxyToConfiguredBackend<{ count?: number }>(
    request,
    `/api/crisis/incidents${search}`
  );
  const proxiedList = extractProxiedList(proxied, 'incidents');
  if (proxiedList) {
    return NextResponse.json({
      success: true,
      count: proxied?.count ?? proxiedList.length,
      source: 'live_backend',
      data: proxiedList,
    });
  }

  const searchParams = request.nextUrl.searchParams;
  const role = searchParams.get('role') || undefined;
  const district = searchParams.get('district') || undefined;

  const token = await resolveBackendToken(request);
  const result = await getLiveIncidents(role, district, token || undefined);
  return NextResponse.json(result);
}
