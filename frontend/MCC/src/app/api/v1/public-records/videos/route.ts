import type { NextRequest } from 'next/server';
import { readForOfficer } from '@/app/api/_lib/officerProxy';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Latest videos from the official YouTube channels. */
export const GET = (request: NextRequest) => readForOfficer(request, '/api/v1/public-records/videos', 'The official video feeds are unavailable.');
