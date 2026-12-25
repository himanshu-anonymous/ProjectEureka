import { NextRequest } from 'next/server';
import { getLiveDistricts } from '@/lib/backendClient';
import { respondWithLiveData } from '@/lib/liveRoute';
import { getDemoDistricts } from '@/lib/serverData';

export async function GET(request: NextRequest) {
  return respondWithLiveData(request, [], getLiveDistricts, getDemoDistricts);
}
