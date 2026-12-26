import { NextRequest, NextResponse } from 'next/server';
import { unavailable } from '@/lib/backendClient';
import { isDemoDataEnabled } from '@/lib/demoMode';
import { respondWithLiveData } from '@/lib/liveRoute';
import { getSessionUser } from '@/lib/sessionUser';
import { getDemoOcrFeed, addServerOcrRecord } from '@/lib/serverData';
import { OCRRecord } from '@/types/dashboard';

const NOT_CONNECTED = 'The OCR feed is not connected to a live source yet.';

export async function GET(request: NextRequest) {
  const sentiment = request.nextUrl.searchParams.get('sentiment') || 'All';
  return respondWithLiveData<OCRRecord[]>(
    request,
    [],
    async () => unavailable([], 503, NOT_CONNECTED),
    (officer) => getDemoOcrFeed(officer).filter((item) => sentiment === 'All' || item.sentiment === sentiment)
  );
}

export async function POST(request: NextRequest) {
  try {
    if (!(await getSessionUser(request))) {
      return NextResponse.json({ success: false, message: 'Please sign in.' }, { status: 401 });
    }
    if (!isDemoDataEnabled()) {
      return NextResponse.json({ success: false, source: 'unavailable', message: NOT_CONNECTED }, { status: 503 });
    }
    const body = await request.json();
    const newRecord: OCRRecord = {
      id: body.id || `ocr-${Date.now()}`,
      source: body.source || 'Saamana',
      timestamp: 'Just now',
      headline:
        body.headline ||
        'Direct administrative review and infrastructure initiatives operational across districts.',
      headlineEn: body.headlineEn || 'Direct administrative review and infrastructure initiatives operational across districts.',
      headlineMr: body.headlineMr || 'जिल्हास्तरीय प्रशासकीय व पायाभूत सुविधांचा तातडीने प्रत्यक्ष आढावा.',
      district: body.district || 'Thane',
      sentiment: body.sentiment || 'Positive',
      confidence: body.confidence || 0.95,
      latency: body.latency || '32s',
    };

    const updated = addServerOcrRecord(newRecord);
    return NextResponse.json({
      success: true,
      source: 'demo',
      message: 'Added to the sample feed only.',
      data: updated[0],
    });
  } catch (error) {
    return NextResponse.json(
      { success: false, message: 'Failed to ingest record', error: String(error) },
      { status: 500 }
    );
  }
}
