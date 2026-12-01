import { NextRequest, NextResponse } from 'next/server';
import {
  getDistrictPositions,
  getDistrictHoardings,
  getDistrictClippings,
  getDistrictSocial,
  getDistrictTv,
} from '@/lib/backendClient';
import { resolveBackendToken } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ code: string; section: string }> }
) {
  try {
    const { code, section } = await context.params;
    const token = await resolveBackendToken(request);

    const s = section.toLowerCase();
    let data;

    if (s === 'positions') {
      data = await getDistrictPositions(code, token || undefined);
    } else if (s === 'hoardings') {
      data = await getDistrictHoardings(code, token || undefined);
    } else if (s === 'clippings') {
      data = await getDistrictClippings(code, token || undefined);
    } else if (s === 'social') {
      data = await getDistrictSocial(code, token || undefined);
    } else if (s === 'tv') {
      data = await getDistrictTv(code, token || undefined);
    } else {
      return NextResponse.json(
        { status: 'error', message: `Unknown district section '${section}'` },
        { status: 400 }
      );
    }

    return NextResponse.json(data);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to fetch district section data';
    return NextResponse.json(
      { status: 'error', message },
      { status: 500 }
    );
  }
}
