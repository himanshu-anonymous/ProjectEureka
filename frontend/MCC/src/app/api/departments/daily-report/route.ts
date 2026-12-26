import { NextRequest } from 'next/server';
import { unavailable } from '@/lib/backendClient';
import { respondWithLiveData } from '@/lib/liveRoute';
import { KONKAN_DAILY_OPERATIONS_REPORT } from '@/lib/serverData';

export async function GET(request: NextRequest) {
  return respondWithLiveData<unknown>(request, null, async () => unavailable(null), () => KONKAN_DAILY_OPERATIONS_REPORT);
}
