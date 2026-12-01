import { NextRequest, NextResponse } from 'next/server';
import { getSourceDetail } from '@/lib/backendClient';
import { resolveBackendToken } from '@/lib/backendAuth';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ type: string; id: string }> }
) {
  try {
    const { type, id } = await context.params;
    const token = await resolveBackendToken(request);
    const data = await getSourceDetail(type, id, token || undefined);

    if (!data) {
      return NextResponse.json(
        { status: 'error', message: `Source item '${type}/${id}' not found` },
        { status: 404 }
      );
    }

    return NextResponse.json(data);
  } catch (error: unknown) {
    const message = error instanceof Error ? error.message : 'Failed to fetch source details';
    return NextResponse.json(
      { status: 'error', message },
      { status: 500 }
    );
  }
}
