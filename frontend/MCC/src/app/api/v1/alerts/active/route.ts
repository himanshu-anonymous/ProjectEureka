import { NextRequest, NextResponse } from 'next/server';
import { fetchFastApiJson, resolveFastApiAuth } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) {
    return NextResponse.json(
      { detail: 'Authentication required to inspect active governance alerts.' },
      { status: 401 }
    );
  }

  const incoming = request.nextUrl.searchParams;
  const qs = new URLSearchParams();
  for (const key of ['district_code', 'lookback_hours', 'min_events', 'page', 'page_size']) {
    const val = incoming.get(key);
    if (val !== null && val.trim() !== '') {
      qs.set(key, val.trim());
    }
  }

  const targetPath = `/api/v1/alerts/active${qs.toString() ? `?${qs.toString()}` : ''}`;
  const res = await fetchFastApiJson(targetPath, { method: 'GET', token });

  if (res.ok) {
    return NextResponse.json({ ...res.data, source_status: 'live' }, { status: 200 });
  }

  if (res.status === 401 || res.status === 403 || res.status === 422) {
    return NextResponse.json(res.data, { status: res.status });
  }

  const page = Number(incoming.get('page') || 1) || 1;
  const pageSize = Number(incoming.get('page_size') || 20) || 20;
  return NextResponse.json(
    {
      evaluated_at: new Date().toISOString(),
      lookback_hours: Number(incoming.get('lookback_hours') || 24) || 24,
      thresholds: {
        negative_ratio_threshold: 0.6,
        min_events: Number(incoming.get('min_events') || 2) || 2,
        sla_warning_minutes: 70,
        sla_deadline_minutes: 90,
      },
      total: 0,
      page,
      page_size: pageSize,
      has_next: false,
      critical_count: 0,
      high_count: 0,
      items: [],
      source_status: 'unavailable',
      message: res.data?.detail || 'Active alerts service is currently unavailable.',
    },
    { status: 200 }
  );
}
