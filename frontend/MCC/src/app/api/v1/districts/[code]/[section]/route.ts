import { NextRequest, NextResponse } from 'next/server';
import {
  getDistrictPositions,
  getDistrictHoardings,
  getDistrictClippings,
  getDistrictSocial,
  getDistrictTv,
  getDistrictReleases,
} from '@/lib/backendClient';
import { mapDistrictSectionError } from '@/lib/districtSectionClient';
import { resolveFastApiAuth } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ code: string; section: string }> }
) {
  try {
    const { code, section } = await context.params;
    const authHeader = request.headers.get('authorization') || request.headers.get('Authorization') || undefined;
    const rawBearer = authHeader?.startsWith('Bearer ') ? authHeader.substring(7).trim() : undefined;
    const { token: resolvedToken } = await resolveFastApiAuth(request);
    const token = resolvedToken || rawBearer;

    const s = section.toLowerCase();
    let data;

    if (s === 'positions') {
      data = await getDistrictPositions(code, token);
    } else if (s === 'hoardings') {
      data = await getDistrictHoardings(code, token);
    } else if (s === 'clippings') {
      data = await getDistrictClippings(code, token);
    } else if (s === 'social') {
      data = await getDistrictSocial(code, token);
    } else if (s === 'tv') {
      data = await getDistrictTv(code, token);
    } else if (s === 'releases') {
      data = await getDistrictReleases(code, token);
    } else {
      return NextResponse.json(
        { status: 'error', message: `Unknown district section '${section}'` },
        { status: 400 }
      );
    }

    return NextResponse.json(data);
  } catch (error: unknown) {
    const mapped = mapDistrictSectionError(error);
    return NextResponse.json(mapped.body, { status: mapped.status });
  }
}
