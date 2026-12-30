import { NextRequest } from 'next/server';
import { getLiveIncidents } from '@/lib/backendClient';
import { respondWithLiveData } from '@/lib/liveRoute';
import { getDemoIncidents } from '@/lib/serverData';

export async function GET(request: NextRequest) {
  return respondWithLiveData(request, [], getLiveIncidents, getDemoIncidents);
}
