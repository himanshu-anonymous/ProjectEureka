import { NextRequest, NextResponse } from 'next/server';
import { getStatewideHoardings } from '@/lib/backendClient';
import { resolveBackendToken } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  try {
    const searchParams = request.nextUrl.searchParams;
    const district = searchParams.get('district_code') || searchParams.get('district') || undefined;
    const department = searchParams.get('department_code') || searchParams.get('department') || undefined;
    const scheme = searchParams.get('scheme') || undefined;

    const token = await resolveBackendToken(request);
    const data = await getStatewideHoardings({ district, department, scheme }, token || undefined);
    return NextResponse.json(data);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to fetch hoardings';
    return NextResponse.json(
      { status: 'error', message },
      { status: 500 }
    );
  }
}
