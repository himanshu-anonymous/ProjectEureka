import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth } from '@/lib/backendAuth';
import { getSourceDetail } from '@/lib/backendClient';
import { backendErrorResponse } from '@/lib/liveRoute';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ type: string; id: string }> }
) {
  try {
    const { type, id } = await context.params;
    const { token } = await resolveFastApiAuth(request);
    if (!token) {
      return NextResponse.json({ status: 'unavailable', detail: 'Please sign in.', message: 'Please sign in.' }, { status: 401 });
    }
    const data = await getSourceDetail(type, id, token);

    if (!data) {
      return NextResponse.json(
        { status: 'error', message: `Source item '${type}/${id}' not found` },
        { status: 404 }
      );
    }

    return NextResponse.json(data);
  } catch (error) {
    return backendErrorResponse(error);
  }
}
