import { NextRequest, NextResponse } from 'next/server';
import { fetchFastApiJson, resolveFastApiAuth } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) {
    return NextResponse.json(
      { detail: 'Authentication required to inspect rebuttal feedback-loop metrics.' },
      { status: 401 }
    );
  }

  const incoming = request.nextUrl.searchParams;
  const qs = new URLSearchParams();
  for (const key of ['district_code', 'page', 'page_size']) {
    const val = incoming.get(key);
    if (val !== null && val.trim() !== '') {
      qs.set(key, val.trim());
    }
  }

  const targetPath = `/api/v1/hermes/feedback-loop${qs.toString() ? `?${qs.toString()}` : ''}`;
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
      total: 0,
      page,
      page_size: pageSize,
      has_next: false,
      summary: {
        improved: 0,
        stable: 0,
        deteriorated: 0,
        insufficient_data: 0,
      },
      items: [],
      source_status: 'unavailable',
      message: res.data?.detail || 'Hermes feedback-loop service is currently unavailable.',
    },
    { status: 200 }
  );
}
