import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getStatewideHoardings } from '@/lib/backendClient';
import { backendErrorResponse } from '@/lib/liveRoute';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  try {
    const searchParams = request.nextUrl.searchParams;
    const district = searchParams.get('district_code') || searchParams.get('district') || undefined;
    const department = searchParams.get('department_code') || searchParams.get('department') || undefined;
    const scheme = searchParams.get('scheme') || undefined;

    const { token } = await resolveFastApiAuth(request);
    if (!token) {
      return NextResponse.json({ status: 'unavailable', message: 'Please sign in.' }, { status: 401 });
    }

    const data = await getStatewideHoardings({ district, department, scheme }, token);
    return NextResponse.json(data);
  } catch (error) {
    return backendErrorResponse(error);
  }
}
