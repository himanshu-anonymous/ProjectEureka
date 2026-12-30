import { NextRequest, NextResponse } from 'next/server';
import { resolveFastApiAuth, type BackendOfficerIdentity } from '@/lib/backendAuth';
import { BackendHttpError, type SourcedResult } from '@/lib/backendClient';
import { isDemoDataEnabled } from '@/lib/demoMode';

/**
 * Serves live data for the officer in the verified session. Query parameters never widen or change the scope.
 * The sample loader runs only in demo mode, and only when live data is unavailable.
 */
export async function respondWithLiveData<T>(
  request: NextRequest,
  empty: T,
  loadLive: (token: string, officer: BackendOfficerIdentity) => Promise<SourcedResult<T>>,
  loadDemo: (officer: BackendOfficerIdentity) => T
) {
  const { token, officer } = await resolveFastApiAuth(request);
  if (!token || !officer) {
    return NextResponse.json(
      { success: false, source: 'unavailable', count: 0, data: empty, message: 'Please sign in.' },
      { status: 401 }
    );
  }

  const result = await loadLive(token, officer);
  if (result.status === 503 && isDemoDataEnabled()) {
    const data = loadDemo(officer);
    return NextResponse.json({ success: true, source: 'demo', count: Array.isArray(data) ? data.length : 1, data });
  }
  const { status, ...body } = result;
  return NextResponse.json(body, { status });
}

export function backendErrorResponse(error: unknown) {
  const status = error instanceof BackendHttpError ? error.status : 503;
  const message = error instanceof BackendHttpError ? error.message : 'Live data is unavailable.';
  return NextResponse.json({ status: 'unavailable', detail: message, message }, { status });
}
