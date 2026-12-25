import {
  DistrictData,
  IncidentData,
  DistrictPositionData,
  SchemeHoardingData,
  ClippingData,
  SocialPostData,
  TvClipData,
  TickerItemData,
  SourceDetailData,
} from '@/types/dashboard';
import { isDemoDataEnabled } from './demoMode';
import { resolveUserDistrictScope, type UserDistrictScope } from './liveEndpoints';
import {
  BackendHttpError,
  getBackendBaseUrl,
  getBackendEndpoint,
  fetchDistrictSectionOrThrowAuth,
  getDistrictPositions,
} from './districtSectionClient';

export {
  BackendHttpError,
  getBackendBaseUrl,
  getBackendEndpoint,
  fetchDistrictSectionOrThrowAuth,
  getDistrictPositions,
};

export interface DistrictMeta {
  code: string;
  nameMr: string;
  division: string;
  id: string;
}

export const MAHARASHTRA_DISTRICT_META: Record<string, DistrictMeta> = {
  'mumbai city': { code: 'MH-01', nameMr: 'मुंबई शहर', division: 'Konkan', id: 'mumbai-city' },
  'mumbai': { code: 'MH-01', nameMr: 'मुंबई शहर', division: 'Konkan', id: 'mumbai-city' },
  'mumbai suburban': { code: 'MH-02', nameMr: 'मुंबई उपनगर', division: 'Konkan', id: 'mumbai-suburban' },
  'palghar': { code: 'MH-03', nameMr: 'पालघर', division: 'Konkan', id: 'palghar' },
  'thane': { code: 'MH-04', nameMr: 'ठाणे', division: 'Konkan', id: 'thane' },
  'raigad': { code: 'MH-05', nameMr: 'रायगड', division: 'Konkan', id: 'raigad' },
  'ratnagiri': { code: 'MH-06', nameMr: 'रत्नागिरी', division: 'Konkan', id: 'ratnagiri' },
  'pune': { code: 'MH-07', nameMr: 'पुणे', division: 'Pune', id: 'pune' },
  'satara': { code: 'MH-08', nameMr: 'सातारा', division: 'Pune', id: 'satara' },
  'solapur': { code: 'MH-09', nameMr: 'सोलापूर', division: 'Pune', id: 'solapur' },
  'kolhapur': { code: 'MH-10', nameMr: 'कोल्हापूर', division: 'Pune', id: 'kolhapur' },
  'sangli': { code: 'MH-11', nameMr: 'सांगली', division: 'Pune', id: 'sangli' },
  'sindhudurg': { code: 'MH-12', nameMr: 'सिंधुदुर्ग', division: 'Konkan', id: 'sindhudurg' },
  'latur': { code: 'MH-13', nameMr: 'लातूर', division: 'Chhatrapati Sambhajinagar', id: 'latur' },
  'dharashiv': { code: 'MH-14', nameMr: 'धाराशिव', division: 'Chhatrapati Sambhajinagar', id: 'dharashiv' },
  'osmanabad': { code: 'MH-14', nameMr: 'धाराशिव', division: 'Chhatrapati Sambhajinagar', id: 'dharashiv' },
  'nanded': { code: 'MH-15', nameMr: 'नांदेड', division: 'Chhatrapati Sambhajinagar', id: 'nanded' },
  'hingoli': { code: 'MH-16', nameMr: 'हिंगोली', division: 'Chhatrapati Sambhajinagar', id: 'hingoli' },
  'chhatrapati sambhajinagar': { code: 'MH-17', nameMr: 'छत्रपती संभाजीनगर', division: 'Chhatrapati Sambhajinagar', id: 'chhatrapati-sambhajinagar' },
  'aurangabad': { code: 'MH-17', nameMr: 'छत्रपती संभाजीनगर', division: 'Chhatrapati Sambhajinagar', id: 'chhatrapati-sambhajinagar' },
  'jalna': { code: 'MH-18', nameMr: 'जालना', division: 'Chhatrapati Sambhajinagar', id: 'jalna' },
  'parbhani': { code: 'MH-19', nameMr: 'परभणी', division: 'Chhatrapati Sambhajinagar', id: 'parbhani' },
  'beed': { code: 'MH-20', nameMr: 'बीड', division: 'Chhatrapati Sambhajinagar', id: 'beed' },
  'nashik': { code: 'MH-21', nameMr: 'नाशिक', division: 'Nashik', id: 'nashik' },
  'jalgaon': { code: 'MH-22', nameMr: 'जळगाव', division: 'Nashik', id: 'jalgaon' },
  'dhule': { code: 'MH-23', nameMr: 'धुळे', division: 'Nashik', id: 'dhule' },
  'nandurbar': { code: 'MH-24', nameMr: 'नंदुरबार', division: 'Nashik', id: 'nandurbar' },
  'ahilyanagar': { code: 'MH-25', nameMr: 'अहिल्यानगर', division: 'Nashik', id: 'ahilyanagar' },
  'ahmednagar': { code: 'MH-25', nameMr: 'अहिल्यानगर', division: 'Nashik', id: 'ahilyanagar' },
  'amravati': { code: 'MH-26', nameMr: 'अमरावती', division: 'Amravati', id: 'amravati' },
  'buldhana': { code: 'MH-27', nameMr: 'बुलढाणा', division: 'Amravati', id: 'buldhana' },
  'washim': { code: 'MH-28', nameMr: 'वाशिम', division: 'Amravati', id: 'washim' },
  'yavatmal': { code: 'MH-29', nameMr: 'यवतमाळ', division: 'Amravati', id: 'yavatmal' },
  'akola': { code: 'MH-30', nameMr: 'अकोला', division: 'Amravati', id: 'akola' },
  'nagpur': { code: 'MH-31', nameMr: 'नागपूर', division: 'Nagpur', id: 'nagpur' },
  'wardha': { code: 'MH-32', nameMr: 'वर्धा', division: 'Nagpur', id: 'wardha' },
  'bhandara': { code: 'MH-33', nameMr: 'भंडारा', division: 'Nagpur', id: 'bhandara' },
  'gondia': { code: 'MH-34', nameMr: 'गोंदिया', division: 'Nagpur', id: 'gondia' },
  'gadchiroli': { code: 'MH-35', nameMr: 'गडचिरोली', division: 'Nagpur', id: 'gadchiroli' },
  'chandrapur': { code: 'MH-36', nameMr: 'चंद्रपूर', division: 'Nagpur', id: 'chandrapur' },
};

export function lookupDistrictMeta(districtName: string): DistrictMeta {
  const key = districtName.toLowerCase().trim();
  return (
    MAHARASHTRA_DISTRICT_META[key] || {
      code: 'MH-00',
      nameMr: districtName,
      division: 'Maharashtra',
      id: key.replace(/\s+/g, '-'),
    }
  );
}

export interface OfficerScope {
  role: string;
  district_code: string | null;
  division: string | null;
}

export type DataSource = 'live_backend' | 'demo' | 'unavailable';

export interface SourcedResult<T> {
  success: boolean;
  source: DataSource;
  status: number;
  count: number;
  data: T;
  message?: string;
}

export function unavailable<T>(data: T, status = 503, message = 'Live data is unavailable.'): SourcedResult<T> {
  return { success: false, source: 'unavailable', status, count: 0, data, message };
}

async function fetchBackendJson(path: string, token: string, timeoutMs: number): Promise<{ status: number; body: any }> {
  try {
    const res = await fetch(getBackendEndpoint(path).toString(), {
      headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(timeoutMs),
    });
    return { status: res.status, body: res.ok ? await res.json() : null };
  } catch {
    return { status: 503, body: null };
  }
}

const failureStatus = (status: number) => (status === 401 || status === 403 ? status : 503);

const isInScope = (district: string, scope: UserDistrictScope) =>
  !scope.permittedCodes || scope.permittedCodes.has(lookupDistrictMeta(district).code);

const numberOrNull = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null);

function mapLeaderboardRow(item: any, rank: number | null): DistrictData {
  const name = String(item.district || '').trim();
  const meta = lookupDistrictMeta(name);
  const metrics = item.raw_metrics || {};
  const pillars = item.pillar_scores || {};
  const netSentiment = numberOrNull(metrics.net_sentiment);
  const crisisRate = parseFloat(metrics.crisis_resolution_rate);

  return {
    id: meta.id,
    rank,
    name,
    nameMr: meta.nameMr,
    division: meta.division,
    releases: numberOrNull(metrics.total_releases),
    sentiment: netSentiment === null ? null : Math.round(((netSentiment + 1) / 2) * 1000) / 10,
    crisisSLA: Number.isFinite(crisisRate) ? crisisRate : null,
    cpi: numberOrNull(item.total_index),
    volumeScore: numberOrNull(pillars.volume),
    sentimentScore: numberOrNull(pillars.sentiment),
    crisisScore: numberOrNull(pillars.crisis_sla),
  };
}

/** District performance for the signed-in officer. Ranks are statewide, so only statewide officers get one. */
export async function getLiveDistricts(token: string, officer: OfficerScope): Promise<SourcedResult<DistrictData[]>> {
  // The backend allows this report 15 seconds before it gives up.
  const { status, body } = await fetchBackendJson('/api/v1/reports/district-performance', token, 16000);
  if (!Array.isArray(body?.leaderboard)) return unavailable([], failureStatus(status));

  const scope = resolveUserDistrictScope(officer.role, officer.division, officer.district_code);
  const data = body.leaderboard
    .filter((item: any) => isInScope(String(item.district || ''), scope))
    .map((item: any, index: number) =>
      mapLeaderboardRow(item, scope.permittedCodes || numberOrNull(item.total_index) === null ? null : index + 1)
    );
  return { success: true, source: 'live_backend', status: 200, count: data.length, data };
}

/** Open crisis tickets for the signed-in officer. */
export async function getLiveIncidents(token: string, officer: OfficerScope): Promise<SourcedResult<IncidentData[]>> {
  const { status, body } = await fetchBackendJson('/api/v1/hermes/dm-pipelines', token, 4500);
  if (!Array.isArray(body)) return unavailable([], failureStatus(status));

  const scope = resolveUserDistrictScope(officer.role, officer.division, officer.district_code);
  const data = body.filter((item: any) => isInScope(String(item.district || ''), scope));
  return { success: true, source: 'live_backend', status: 200, count: data.length, data };
}

const mean = (values: (number | null)[]) => {
  const known = values.filter((value): value is number => value !== null);
  return known.length ? Math.round((known.reduce((sum, value) => sum + value, 0) / known.length) * 10) / 10 : null;
};

/** Totals derived from the district report. Values nobody reported stay null. */
export function summariseDistricts(districts: DistrictData[]) {
  const releases = districts.map((d) => d.releases).filter((value): value is number => value !== null);
  return {
    districtCount: districts.length,
    totalReleases: releases.length ? releases.reduce((sum, value) => sum + value, 0) : null,
    sentimentPercent: mean(districts.map((d) => d.sentiment)),
    crisisSlaPercent: mean(districts.map((d) => d.crisisSLA)),
  };
}

export async function getLiveOverviewMetrics(
  token: string,
  officer: OfficerScope
): Promise<SourcedResult<ReturnType<typeof summariseDistricts> | null>> {
  const result = await getLiveDistricts(token, officer);
  return { ...result, data: result.success ? summariseDistricts(result.data) : null };
}

async function fetchBackendOrThrow<T>(path: string, token?: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(getBackendEndpoint(path).toString(), {
      cache: 'no-store',
      headers: { Accept: 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      signal: AbortSignal.timeout(8000),
    });
  } catch {
    throw new BackendHttpError(503, 'Live data is unavailable.');
  }
  if (res.ok) return res.json();

  const body = await res.json().catch(() => null);
  const isClientError = res.status >= 400 && res.status < 500;
  throw new BackendHttpError(
    isClientError ? res.status : 503,
    (isClientError && typeof body?.detail === 'string' && body.detail) || 'Live data is unavailable.'
  );
}

// --- Meeting Changes Data Foundation Client API ---

export async function getLiveTickerItems(): Promise<{
  status: string;
  total_items: number;
  is_live: boolean;
  provenance: string;
  items: TickerItemData[];
}> {
  try {
    const endpoint = getBackendEndpoint('/api/v1/ticker');
    const res = await fetch(endpoint.toString(), {
      next: { revalidate: 30 },
      headers: { Accept: 'application/json' },
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {}

  if (!isDemoDataEnabled()) {
    return { status: 'unavailable', total_items: 0, is_live: false, provenance: 'unavailable', items: [] };
  }
  return {
    status: 'demo',
    total_items: 6,
    is_live: false,
    provenance: 'synthetic',
    items: [
      {
        id: 'TCK-FB-01',
        kind: 'HEADLINE',
        text_en: 'Majhi Ladki Bahin Yojana: Over 1.85 crore women receive direct financial transfer across 36 Maharashtra districts.',
        text_mr: 'मुख्यमंत्री माझी लाडकी बहीण योजना: राज्यातील १.८५ कोटींहून अधिक भगिनींच्या खात्यात थेट अनुदान हस्तांतरित.',
        link_url: '/sources/clipping/CLIP-MH01-001',
        provenance: 'synthetic',
      },
      {
        id: 'TCK-FB-02',
        kind: 'ALERT',
        text_en: 'WEATHER ADVISORY: IMD issues yellow alert for Konkan & Vidarbha districts; Disaster Management teams on standby.',
        text_mr: "हवामान इशारा: कोकण व विदर्भ जिल्ह्यांना 'येलो अलर्ट'; आपत्ती व्यवस्थापन यंत्रणा दक्ष.",
        link_url: '/sources/clipping/CLIP-MH04-001',
        provenance: 'synthetic',
      },
      {
        id: 'TCK-FB-03',
        kind: 'ANNOUNCEMENT',
        text_en: 'DGIPR Command Center activates 24x7 fact-check desk to counter election and policy misinformation in real time.',
        text_mr: 'माहिती व जनसंपर्क महासंचालनालयाचे २४x७ फॅक्ट-चेक नियंत्रण कक्ष कार्यान्वित; अफवांचे तत्काळ खंडन.',
        link_url: '/sources/social/SOC-MH07-001',
        provenance: 'synthetic',
      },
      {
        id: 'TCK-FB-04',
        kind: 'HEADLINE',
        text_en: 'Thane district achieves 95.45 composite index, ranking #1 in state governance & public service delivery.',
        text_mr: 'ठाणे जिल्हा ९५.४५ गुणांसह राज्यात प्रथम क्रमांकावर; उत्कृष्ट संनियंत्रण कामगिरी.',
        link_url: '/sources/clipping/CLIP-MH04-002',
        provenance: 'synthetic',
      },
      {
        id: 'TCK-FB-05',
        kind: 'ALERT',
        text_en: 'FACT-CHECK: Clarification issued regarding stamp duty rumours; official portal guidelines remain unchanged.',
        text_mr: 'सत्यता पडताळणी: मुद्रांक शुल्काबाबत समाजमाध्यमांवरील संदेश दिशाभूल करणारे; अधिकृत पोर्टलवरील नियम कायम.',
        link_url: '/sources/social/SOC-MH02-001',
        provenance: 'synthetic',
      },
      {
        id: 'TCK-FB-06',
        kind: 'ANNOUNCEMENT',
        text_en: 'Maha Agri Solar Feeder 2.0 crosses 7,000 MW capacity benchmark for daytime agricultural power supply.',
        text_mr: 'सौर कृषी वाहिनी २.०: शेतकऱ्यांना दिवसा अखंड वीजपुरवठ्यासाठी ७,००० मेगावॅटचे उद्दिष्ट दृष्टिक्षेपात.',
        link_url: '/sources/clipping/CLIP-MH21-001',
        provenance: 'synthetic',
      },
    ],
  };
}

// District positions fetcher is implemented in ./districtSectionClient and re-exported above.

export async function getStatewideHoardings(
  filter?: { district?: string; department?: string; scheme?: string },
  token?: string
): Promise<{ status: string; total_hoardings: number; hoardings: SchemeHoardingData[]; provenance: string }> {
  const params = new URLSearchParams();
  if (filter?.district) params.set('district_code', filter.district);
  if (filter?.department) params.set('department_code', filter.department);
  if (filter?.scheme) params.set('scheme', filter.scheme);

  return fetchBackendOrThrow(`/api/v1/hoardings${params.size ? `?${params}` : ''}`, token);
}

export const getHoardings = getStatewideHoardings;

export async function getDistrictHoardings(
  districtCode: string,
  token?: string
): Promise<{ status: string; district_code: string; total_hoardings: number; hoardings: SchemeHoardingData[]; provenance: string }> {
  try {
    const endpoint = getBackendEndpoint(`/api/v1/districts/${districtCode}/hoardings`);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const res = await fetch(endpoint.toString(), {
      next: { revalidate: 60 },
      headers,
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {}

  return {
    status: 'success',
    district_code: districtCode,
    total_hoardings: 0,
    provenance: 'synthetic',
    hoardings: [],
  };
}

export async function getDistrictClippings(
  districtCode: string,
  token?: string
): Promise<{ status: string; district_code: string; total_clippings: number; clippings: ClippingData[]; provenance: string }> {
  try {
    const endpoint = getBackendEndpoint(`/api/v1/districts/${districtCode}/clippings`);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const res = await fetch(endpoint.toString(), {
      next: { revalidate: 60 },
      headers,
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {}

  return {
    status: 'success',
    district_code: districtCode,
    total_clippings: 0,
    provenance: 'synthetic',
    clippings: [],
  };
}

export async function getDistrictSocial(
  districtCode: string,
  token?: string
): Promise<{ status: string; district_code: string; total_social_posts: number; social_posts: SocialPostData[]; provenance: string }> {
  try {
    const endpoint = getBackendEndpoint(`/api/v1/districts/${districtCode}/social`);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const res = await fetch(endpoint.toString(), {
      next: { revalidate: 60 },
      headers,
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {}

  return {
    status: 'success',
    district_code: districtCode,
    total_social_posts: 0,
    provenance: 'synthetic',
    social_posts: [],
  };
}

export async function getDistrictTv(
  districtCode: string,
  token?: string
): Promise<{ status: string; district_code: string; total_tv_clips: number; tv_clips: TvClipData[]; provenance: string }> {
  try {
    const endpoint = getBackendEndpoint(`/api/v1/districts/${districtCode}/tv`);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const res = await fetch(endpoint.toString(), {
      next: { revalidate: 60 },
      headers,
    });
    if (res.ok) {
      return await res.json();
    }
  } catch {}

  return {
    status: 'success',
    district_code: districtCode,
    total_tv_clips: 0,
    provenance: 'synthetic',
    tv_clips: [],
  };
}

/** Returns null when the record does not exist, and throws when the source store cannot be read. */
export async function getSourceDetail(
  sourceType: string,
  sourceId: string,
  token?: string
): Promise<SourceDetailData | null> {
  try {
    return await fetchBackendOrThrow(
      `/api/v1/sources/${encodeURIComponent(sourceType)}/${encodeURIComponent(sourceId)}`,
      token
    );
  } catch (error) {
    if (error instanceof BackendHttpError && error.status === 404) return null;
    throw error;
  }
}
