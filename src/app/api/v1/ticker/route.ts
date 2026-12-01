import { NextRequest, NextResponse } from 'next/server';
import { getLiveTickerItems } from '@/lib/backendClient';
import { resolveBackendToken } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  try {
    const token = await resolveBackendToken(request);
    const data = await getLiveTickerItems(token || undefined);
    return NextResponse.json(data);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to fetch ticker items';
    return NextResponse.json(
      { status: 'error', message },
      { status: 500 }
    );
  }
}
