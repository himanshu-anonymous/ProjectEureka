import { NextRequest } from 'next/server';
import { unavailable } from '@/lib/backendClient';
import { respondWithLiveData } from '@/lib/liveRoute';
import { POINTS_LOST_DATA } from '@/data/pointsLostData';

export async function GET(request: NextRequest) {
  return respondWithLiveData<unknown>(request, null, async () => unavailable(null), () => POINTS_LOST_DATA);
}
