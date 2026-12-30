import { NextRequest, NextResponse } from 'next/server';
import { getBackendEndpoint } from '@/lib/backendClient';
import { fetchFastApiJson, resolveFastApiAuth } from '@/lib/backendAuth';
import {
  MAHARASHTRA_36_DISTRICTS,
  filterStgnnMatrixByScope,
  resolveDistrictCode,
  resolveUserDistrictScope,
} from '@/lib/liveEndpoints';
import type { StgnnDistrictRiskItem } from '@/types/dashboard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const STGNN_RSI_GAP_MESSAGE =
  'FastAPI currently exposes single-district STGNN forecasts via POST /api/v1/copilot/query (tool_forecast) and Neo4j graph projections via GET /api/v1/graph/spatio-temporal, without a dedicated 36-district REST forecast endpoint.';

async function probeSingleDistrictCopilotForecast(
  districtCode: string,
  token: string
): Promise<StgnnDistrictRiskItem & { provenance?: string; as_of?: string; source_status: string } | null> {
  try {
    const endpoint = getBackendEndpoint('/api/v1/copilot/query');
    const res = await fetch(endpoint.toString(), {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        query: `Show STGNN 6-hour diffusion forecast for ${districtCode}`,
        language: 'en',
      }),
      cache: 'no-store',
      signal: AbortSignal.timeout(5000),
    });

    if (!res.ok) return null;
    const rawSse = await res.text();
    const lines = rawSse.split('\n');
    let lastEvent = '';
    for (const line of lines) {
      if (line.startsWith('event:')) {
        lastEvent = line.slice(6).trim();
      } else if (line.startsWith('data:') && lastEvent === 'done') {
        const parsed = JSON.parse(line.slice(5).trim());
        const evItems: any[] = parsed?.evidence_pack?.items || [];
        const forecastItem = evItems.find(
          (item) =>
            String(item?.id || '').startsWith('E_forecast_') ||
            item?.source_table === 'diffusion_forecasts' ||
            item?.source_table === 'stgnn_forecast_artifacts'
        );
        const data = forecastItem?.data;
        if (data && typeof data.diffusion_risk_index === 'number') {
          const catalogIdx = MAHARASHTRA_36_DISTRICTS.findIndex((d) => d.code === districtCode);
          const catalog = catalogIdx >= 0 ? MAHARASHTRA_36_DISTRICTS[catalogIdx] : null;
          const score = Number(data.diffusion_risk_index);
          const riskLevel =
            score >= 0.75 ? 'CRITICAL' : score >= 0.5 ? 'HIGH' : score >= 0.25 ? 'MEDIUM' : 'LOW';
          return {
            district_id: catalogIdx >= 0 ? catalogIdx + 1 : 0,
            district_code: districtCode,
            district_name: catalog?.name || districtCode,
            division: catalog?.division || 'Maharashtra',
            risk_score: score,
            risk_level: riskLevel,
            forecasted_volume_6h: data.forecasted_volume_6h ?? null,
            forecasted_rumors_6h: data.forecasted_rumors_6h ?? null,
            spread_velocity: data.spread_velocity,
            predicted_contagion_districts: data.predicted_contagion_districts,
            provenance: data.provenance || 'unknown',
            as_of: data.as_of,
            source_status: parsed.source_status || 'unavailable',
          };
        }
      }
    }
  } catch {}
  return null;
}

export async function GET(request: NextRequest) {
  const { token, officer } = await resolveFastApiAuth(request);
  if (!token || !officer) {
    return NextResponse.json(
      { detail: 'Authentication required to inspect STGNN 36-district risk forecasts.' },
      { status: 401 }
    );
  }

  const scope = resolveUserDistrictScope(officer.role, officer.division, officer.district_code);
  const requestedRaw = request.nextUrl.searchParams.get('district_code');
  const requestedCode = requestedRaw ? resolveDistrictCode(requestedRaw) || requestedRaw.trim().toUpperCase() : null;

  if (requestedCode && scope.permittedCodes && !scope.permittedCodes.has(requestedCode)) {
    return NextResponse.json(
      { detail: `Access denied: ${requestedCode} is outside your assigned RBAC scope.` },
      { status: 403 }
    );
  }

  const stgnnPath = process.env.STGNN_FORECAST_ENDPOINT || '/api/v1/predictive/stgnn';
  const liveRes = await fetchFastApiJson(stgnnPath, { method: 'GET', token, timeoutMs: 3500 });

  if (liveRes.ok && Array.isArray(liveRes.data?.district_risk_matrix)) {
    let matrix = filterStgnnMatrixByScope(liveRes.data.district_risk_matrix, scope);
    if (requestedCode) {
      matrix = matrix.filter((item) => item.district_code === requestedCode);
    }
    return NextResponse.json({
      ...liveRes.data,
      total_districts_monitored: matrix.length,
      district_risk_matrix: matrix,
      provenance: liveRes.data.provenance || 'unknown',
      source_status: liveRes.data.source_status || 'unavailable',
    });
  }

  if (liveRes.status === 401 || liveRes.status === 403) {
    return NextResponse.json(liveRes.data, { status: liveRes.status });
  }

  // Optional single-district live probe via FastAPI Copilot tool_forecast when explicitly requested
  const probeCopilot = request.nextUrl.searchParams.get('probe_copilot') === '1';
  const probeCode = requestedCode || scope.lockedDistrictCode;
  if (probeCopilot && probeCode) {
    const probed = await probeSingleDistrictCopilotForecast(probeCode, token);
    if (probed) {
      return NextResponse.json({
        forecast_timestamp: probed.as_of || new Date().toISOString(),
        forecast_horizon_hours: 6,
        total_districts_monitored: 1,
        provenance: probed.provenance || 'unknown',
        source_status: probed.source_status,
        district_risk_matrix: [probed],
        rsi_gap: STGNN_RSI_GAP_MESSAGE,
        message: `Single-district live forecast retrieved via Copilot tool_forecast for ${probeCode}.`,
      });
    }
  }

  return NextResponse.json({
    forecast_timestamp: new Date().toISOString(),
    forecast_horizon_hours: 6,
    total_districts_monitored: scope.permittedDistricts.length,
    provenance: 'unavailable',
    source_status: 'unavailable',
    district_risk_matrix: [],
    rsi_gap: STGNN_RSI_GAP_MESSAGE,
    message: liveRes.unreachable
      ? 'FastAPI backend is unreachable; live STGNN risk forecast unavailable.'
      : STGNN_RSI_GAP_MESSAGE,
  });
}
