import { NextRequest } from 'next/server';
import { getLiveOverviewMetrics } from '@/lib/backendClient';
import { respondWithLiveData } from '@/lib/liveRoute';
import { getDemoOverviewMetrics } from '@/lib/serverData';

export async function GET(request: NextRequest) {
  return respondWithLiveData(request, null, getLiveOverviewMetrics, getDemoOverviewMetrics);
}
