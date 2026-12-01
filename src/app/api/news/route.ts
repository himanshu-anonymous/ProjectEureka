import { NextRequest, NextResponse } from 'next/server';
import { getServerNewsQueue, addServerNewsItem } from '@/lib/serverData';
import { extractProxiedList, extractProxiedPayload, tryProxyToConfiguredBackend } from '@/lib/backendAuth';
import { NewsQueueItem } from '@/types/dashboard';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  try {
    const search = request.nextUrl?.search || '';
    const proxied = await tryProxyToConfiguredBackend<{
      total?: number;
      page?: number;
      limit?: number;
      totalPages?: number;
    }>(request, `/api/news${search}`);
    const proxiedList = extractProxiedList(proxied, 'news', 'articles');
    if (proxiedList) {
      return NextResponse.json({
        success: true,
        source: 'live_backend',
        total: proxied?.total ?? proxiedList.length,
        page: proxied?.page ?? 1,
        limit: proxied?.limit ?? proxiedList.length,
        totalPages: proxied?.totalPages ?? 1,
        data: proxiedList,
      });
    }

    const { searchParams } = request.nextUrl;
    const district = searchParams.get('district') || undefined;
    const sentiment = searchParams.get('sentiment') || undefined;
    const channel = searchParams.get('channel') || undefined;
    const verification = searchParams.get('verification') || undefined;
    const q = searchParams.get('search') || undefined;
    const limit = parseInt(searchParams.get('limit') || '50', 10);
    const page = parseInt(searchParams.get('page') || '1', 10);

    const filtered = getServerNewsQueue(district, sentiment, channel, verification, q);

    const totalCount = filtered.length;
    const startIndex = (page - 1) * limit;
    const paginatedData = filtered.slice(startIndex, startIndex + limit);

    return NextResponse.json({
      success: true,
      source: 'demo_fallback',
      total: totalCount,
      page,
      limit,
      totalPages: Math.ceil(totalCount / limit),
      data: paginatedData,
    });
  } catch (error) {
    return NextResponse.json(
      { success: false, message: 'Failed to retrieve news data', error: String(error) },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  try {
    const body = await request.json();

    const proxied = await tryProxyToConfiguredBackend<{ message?: string; data?: unknown }>(
      request,
      '/api/news',
      { method: 'POST', body }
    );
    const proxiedItem = extractProxiedPayload(proxied);
    if (proxiedItem) {
      return NextResponse.json({
        success: true,
        source: 'live_backend',
        message: proxied?.message || 'News item ingested successfully.',
        data: proxiedItem,
      });
    }

    const now = new Date();
    const hours = String(now.getHours()).padStart(2, '0');
    const minutes = String(now.getMinutes()).padStart(2, '0');
    const seconds = String(now.getSeconds()).padStart(2, '0');

    const newItem: NewsQueueItem = {
      id: body.id || `NQ-${Date.now().toString().slice(-4)}`,
      source: body.source || 'Digital Wire',
      sourceShort: body.sourceShort || 'Digital',
      url: body.url || 'https://dgipr.maharashtra.gov.in',
      sources: body.sources || [
        { name: 'Digital Wire', nameMr: 'डिजिटल वृत्त', url: 'https://dgipr.maharashtra.gov.in', type: 'Digital' },
      ],
      channelType: body.channelType || 'Digital',
      newsEn: body.newsEn || 'Statewide infrastructure and administrative review update.',
      newsMr: body.newsMr || 'राज्यव्यापी पायाभूत सुविधा व प्रशासकीय आढावा वृत्त.',
      district: body.district || 'Thane',
      scoring: body.scoring || 85,
      scoreLevel: body.scoreLevel || 'High',
      sentiment: body.sentiment || 'Positive',
      verification: body.verification || 'Verified',
      credibilityScore: body.credibilityScore || 94,
      credibilityTier: body.credibilityTier || 'Tier-1 Accredited',
      volumes: body.volumes || '120.0K Reach',
      impressions: body.impressions || '320.0K views',
      timestamp: `${hours}:${minutes}:${seconds}`,
    };

    addServerNewsItem(newItem);

    return NextResponse.json({
      success: true,
      source: 'demo_fallback',
      message: 'News item ingested successfully.',
      data: newItem,
    });
  } catch (error) {
    return NextResponse.json(
      { success: false, message: 'Failed to ingest news item', error: String(error) },
      { status: 500 }
    );
  }
}
