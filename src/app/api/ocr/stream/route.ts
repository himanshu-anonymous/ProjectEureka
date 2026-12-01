import { NextRequest, NextResponse } from 'next/server';
import { getServerOcrFeed, addServerOcrRecord } from '@/lib/serverData';
import { extractProxiedList, extractProxiedPayload, tryProxyToConfiguredBackend } from '@/lib/backendAuth';
import { OCRRecord } from '@/types/dashboard';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const search = request.nextUrl?.search || '';
  const proxied = await tryProxyToConfiguredBackend<{ count?: number }>(
    request,
    `/api/ocr/stream${search}`
  );
  const proxiedList = extractProxiedList(proxied, 'records', 'clippings');
  if (proxiedList) {
    return NextResponse.json({
      success: true,
      source: 'live_backend',
      count: proxied?.count ?? proxiedList.length,
      data: proxiedList,
    });
  }

  const searchParams = request.nextUrl.searchParams;
  const sentiment = searchParams.get('sentiment') || 'All';
  const district = searchParams.get('district') || 'All';

  const feed = getServerOcrFeed(sentiment, district);
  return NextResponse.json({ success: true, source: 'demo_fallback', count: feed.length, data: feed });
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();

    const proxied = await tryProxyToConfiguredBackend<{ message?: string; data?: unknown }>(
      request,
      '/api/ocr/stream',
      { method: 'POST', body }
    );
    const proxiedRecord = extractProxiedPayload(proxied);
    if (proxiedRecord) {
      return NextResponse.json({
        success: true,
        source: 'live_backend',
        message: proxied?.message || 'New OCR record ingested.',
        data: proxiedRecord,
      });
    }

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
      source: 'demo_fallback',
      message: 'New OCR record ingested.',
      data: updated[0],
    });
  } catch (error) {
    return NextResponse.json(
      { success: false, message: 'Failed to ingest record', error: String(error) },
      { status: 500 }
    );
  }
}
