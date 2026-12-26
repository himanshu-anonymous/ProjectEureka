import type { NextRequest } from 'next/server';
import { readForOfficer } from '@/app/api/_lib/officerProxy';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Recent news and releases for the signed-in officer's area. */
export const GET = (request: NextRequest) => readForOfficer(request, '/api/v1/activity', 'Recent records are unavailable.');
