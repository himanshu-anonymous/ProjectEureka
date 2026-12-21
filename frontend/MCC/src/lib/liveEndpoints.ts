// Pure TypeScript client helpers & RBAC utilities for live FastAPI governance endpoints.
// Note: No '@/' path aliases here so Node's --experimental-strip-types test runner can import directly.

import type {
  ActiveAlertsResponse,
  PrintClippingRequestPayload,
  PrintClippingResponse,
  RebuttalFeedbackResponse,
  StgnnDistrictRiskItem,
  StgnnForecastResponse,
  UserRole,
} from '../types/dashboard.ts';

export const MAX_PRINT_CLIPPING_BYTES = 10 * 1024 * 1024;
export const ALLOWED_PRINT_IMAGE_MIME_TYPES = [
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/tiff',
] as const;

export interface DistrictCatalogEntry {
  code: string;
  name: string;
  nameMr: string;
  division: string;
}

export const MAHARASHTRA_36_DISTRICTS: DistrictCatalogEntry[] = [
  { code: 'MH-01', name: 'Mumbai City', nameMr: 'मुंबई शहर', division: 'Konkan' },
  { code: 'MH-02', name: 'Mumbai Suburban', nameMr: 'मुंबई उपनगर', division: 'Konkan' },
  { code: 'MH-03', name: 'Palghar', nameMr: 'पालघर', division: 'Konkan' },
  { code: 'MH-04', name: 'Thane', nameMr: 'ठाणे', division: 'Konkan' },
  { code: 'MH-05', name: 'Raigad', nameMr: 'रायगड', division: 'Konkan' },
  { code: 'MH-06', name: 'Ratnagiri', nameMr: 'रत्नागिरी', division: 'Konkan' },
  { code: 'MH-07', name: 'Pune', nameMr: 'पुणे', division: 'Pune' },
  { code: 'MH-08', name: 'Satara', nameMr: 'सातारा', division: 'Pune' },
  { code: 'MH-09', name: 'Solapur', nameMr: 'सोलापूर', division: 'Pune' },
  { code: 'MH-10', name: 'Kolhapur', nameMr: 'कोल्हापूर', division: 'Pune' },
  { code: 'MH-11', name: 'Sangli', nameMr: 'सांगली', division: 'Pune' },
  { code: 'MH-12', name: 'Sindhudurg', nameMr: 'सिंधुदुर्ग', division: 'Konkan' },
  { code: 'MH-13', name: 'Latur', nameMr: 'लातूर', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-14', name: 'Dharashiv', nameMr: 'धाराशिव', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-15', name: 'Nanded', nameMr: 'नांदेड', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-16', name: 'Hingoli', nameMr: 'हिंगोली', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-17', name: 'Chhatrapati Sambhajinagar', nameMr: 'छत्रपती संभाजीनगर', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-18', name: 'Jalna', nameMr: 'जालना', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-19', name: 'Parbhani', nameMr: 'परभणी', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-20', name: 'Beed', nameMr: 'बीड', division: 'Chhatrapati Sambhajinagar' },
  { code: 'MH-21', name: 'Nashik', nameMr: 'नाशिक', division: 'Nashik' },
  { code: 'MH-22', name: 'Jalgaon', nameMr: 'जळगाव', division: 'Nashik' },
  { code: 'MH-23', name: 'Dhule', nameMr: 'धुळे', division: 'Nashik' },
  { code: 'MH-24', name: 'Nandurbar', nameMr: 'नंदुरबार', division: 'Nashik' },
  { code: 'MH-25', name: 'Ahilyanagar', nameMr: 'अहिल्यानगर', division: 'Nashik' },
  { code: 'MH-26', name: 'Amravati', nameMr: 'अमरावती', division: 'Amravati' },
  { code: 'MH-27', name: 'Buldhana', nameMr: 'बुलढाणा', division: 'Amravati' },
  { code: 'MH-28', name: 'Washim', nameMr: 'वाशिम', division: 'Amravati' },
  { code: 'MH-29', name: 'Yavatmal', nameMr: 'यवतमाळ', division: 'Amravati' },
  { code: 'MH-30', name: 'Akola', nameMr: 'अकोला', division: 'Amravati' },
  { code: 'MH-31', name: 'Nagpur', nameMr: 'नागपूर', division: 'Nagpur' },
  { code: 'MH-32', name: 'Wardha', nameMr: 'वर्धा', division: 'Nagpur' },
  { code: 'MH-33', name: 'Bhandara', nameMr: 'भंडारा', division: 'Nagpur' },
  { code: 'MH-34', name: 'Gondia', nameMr: 'गोंदिया', division: 'Nagpur' },
  { code: 'MH-35', name: 'Gadchiroli', nameMr: 'गडचिरोली', division: 'Nagpur' },
  { code: 'MH-36', name: 'Chandrapur', nameMr: 'चंद्रपूर', division: 'Nagpur' },
];

const DISTRICT_ALIAS_TO_CODE: Record<string, string> = {
  mumbai: 'MH-01',
  'mumbai city': 'MH-01',
  'mumbai-city': 'MH-01',
  'mumbai suburban': 'MH-02',
  'mumbai-suburban': 'MH-02',
  osmanabad: 'MH-14',
  aurangabad: 'MH-17',
  'chhatrapati sambhajinagar': 'MH-17',
  'chhatrapati-sambhajinagar': 'MH-17',
  ahmednagar: 'MH-25',
  ahilyanagar: 'MH-25',
};

for (const d of MAHARASHTRA_36_DISTRICTS) {
  DISTRICT_ALIAS_TO_CODE[d.code.toLowerCase()] = d.code;
  DISTRICT_ALIAS_TO_CODE[d.name.toLowerCase()] = d.code;
  DISTRICT_ALIAS_TO_CODE[d.name.toLowerCase().replace(/\s+/g, '-')] = d.code;
}

export function resolveDistrictCode(districtOrCode?: string | null): string | null {
  if (!districtOrCode) return null;
  const cleaned = districtOrCode.trim().toLowerCase();
  if (!cleaned || cleaned === 'all' || cleaned === 'active districts') return null;
  if (/^mh-\d{2}$/i.test(cleaned)) return cleaned.toUpperCase();
  return DISTRICT_ALIAS_TO_CODE[cleaned] || null;
}

export interface UserDistrictScope {
  scopeType: 'all' | 'division' | 'district';
  permittedDistricts: DistrictCatalogEntry[];
  permittedCodes: Set<string> | null;
  lockedDistrictCode: string | null;
  division: string | null;
}

export function resolveUserDistrictScope(
  role: UserRole | string,
  division?: string | null,
  district?: string | null
): UserDistrictScope {
  if (role === 'dg_admin' || role === 'DG State Admin') {
    return {
      scopeType: 'all',
      permittedDistricts: MAHARASHTRA_36_DISTRICTS,
      permittedCodes: null,
      lockedDistrictCode: null,
      division: null,
    };
  }

  if (role === 'director_konkan' || role === 'Division Head') {
    const targetDiv = (division || 'Konkan').trim().toLowerCase();
    const list = MAHARASHTRA_36_DISTRICTS.filter(
      (d) => d.division.toLowerCase() === targetDiv
    );
    const effective = list.length > 0 ? list : MAHARASHTRA_36_DISTRICTS.filter((d) => d.division === 'Konkan');
    return {
      scopeType: 'division',
      permittedDistricts: effective,
      permittedCodes: new Set(effective.map((d) => d.code)),
      lockedDistrictCode: null,
      division: effective[0]?.division || 'Konkan',
    };
  }

  const code = resolveDistrictCode(district) || 'MH-03';
  const entry = MAHARASHTRA_36_DISTRICTS.filter((d) => d.code === code);
  return {
    scopeType: 'district',
    permittedDistricts: entry.length > 0 ? entry : [MAHARASHTRA_36_DISTRICTS[2]],
    permittedCodes: new Set([code]),
    lockedDistrictCode: code,
    division: entry[0]?.division || division || null,
  };
}

export function filterStgnnMatrixByScope(
  matrix: StgnnDistrictRiskItem[],
  scope: UserDistrictScope
): StgnnDistrictRiskItem[] {
  if (!Array.isArray(matrix)) return [];
  if (!scope.permittedCodes) return matrix;
  return matrix.filter((item) => scope.permittedCodes!.has(String(item.district_code || '').toUpperCase()));
}

export interface NormalizedClippingResult {
  ok: true;
  payload: PrintClippingRequestPayload;
}

export interface NormalizedClippingError {
  ok: false;
  error: string;
}

export function validateAndBuildPrintClippingPayload(input: {
  headline?: string;
  summary?: string;
  outlet?: string;
  district_code?: string;
  source_url?: string;
  clipping_image_url?: string;
  image_base64?: string;
  mime_type?: string;
  languages?: string;
  imageByteLength?: number;
}): NormalizedClippingResult | NormalizedClippingError {
  const headline = (input.headline || '').trim();
  const summary = (input.summary || '').trim();
  const outlet = (input.outlet || '').trim() || 'Print Clipping Desk';
  const districtCode = resolveDistrictCode(input.district_code) || (input.district_code || '').trim().toUpperCase() || undefined;
  const sourceUrl = (input.source_url || '').trim() || undefined;
  const clippingImageUrl = (input.clipping_image_url || '').trim() || undefined;
  const imageBase64 = (input.image_base64 || '').trim() || undefined;
  const mimeType = ((input.mime_type || 'image/png').split(';', 1)[0] || 'image/png').trim().toLowerCase();
  const languages = (input.languages || 'mar+hin+eng').trim() || 'mar+hin+eng';

  if (!headline && !summary && !imageBase64) {
    return {
      ok: false,
      error: 'Provide a scanned clipping image or enter a headline/summary before submitting.',
    };
  }

  if (sourceUrl && !/^https?:\/\//i.test(sourceUrl)) {
    return {
      ok: false,
      error: 'Source URL must begin with http:// or https://.',
    };
  }

  if (imageBase64) {
    if (!ALLOWED_PRINT_IMAGE_MIME_TYPES.includes(mimeType as (typeof ALLOWED_PRINT_IMAGE_MIME_TYPES)[number])) {
      return {
        ok: false,
        error: `Unsupported image type '${mimeType}'. Allowed: PNG, JPEG, WebP, or TIFF.`,
      };
    }
    if (typeof input.imageByteLength === 'number' && input.imageByteLength > MAX_PRINT_CLIPPING_BYTES) {
      return {
        ok: false,
        error: 'Image exceeds the 10 MiB maximum upload limit.',
      };
    }
  }

  return {
    ok: true,
    payload: {
      ...(headline ? { headline } : {}),
      ...(summary ? { summary } : {}),
      outlet,
      ...(districtCode ? { district_code: districtCode } : {}),
      ...(sourceUrl ? { source_url: sourceUrl } : {}),
      ...(clippingImageUrl ? { clipping_image_url: clippingImageUrl } : {}),
      ...(imageBase64 ? { image_base64: imageBase64 } : {}),
      mime_type: mimeType,
      languages,
    },
  };
}

export function formatPrintOcrOutcomeNotice(
  result: PrintClippingResponse,
  lang: 'en' | 'mr' = 'en'
): { tone: 'success' | 'warning'; message: string } {
  if (result.ocr?.available === false || result.ocr?.status === 'unavailable') {
    const detail = result.ocr?.detail || 'Tesseract OCR runtime is unavailable in this deployment.';
    return {
      tone: 'warning',
      message:
        lang === 'mr'
          ? `कात्रण नोंद झाले (${result.clipping_id}), परंतु सर्व्हरवर OCR इंजिन उपलब्ध नसल्याने मजकूर विश्लेषण मर्यादित राहिले (${detail}).`
          : `Clipping ingested (${result.clipping_id}) using operator metadata (${result.provenance}). OCR engine unavailable: ${detail}`,
    };
  }

  if (result.ocr?.status === 'empty') {
    return {
      tone: 'warning',
      message:
        lang === 'mr'
          ? `कात्रण नोंद झाले (${result.clipping_id}), परंतु प्रतिमेतून OCR मजकूर मिळाला नाही; मथळा/सारांश जतन केला.`
          : `Clipping ingested (${result.clipping_id}), but OCR returned no extractable text; operator metadata saved.`,
    };
  }

  return {
    tone: 'success',
    message:
      lang === 'mr'
        ? `कात्रण यशस्वीरित्या OCR व IRF पाइपलाइनमध्ये नोंदवले (${result.clipping_id} · ${result.district_code}).`
        : `Clipping ingested & OCR extracted (${result.clipping_id} · ${result.district_code} · IRF dispatched: ${result.dispatched ? 'Yes' : 'Queued'}).`,
  };
}

function buildAuthHeaders(token?: string | null, extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...extra,
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

export async function fetchActiveAlerts(
  params: {
    district_code?: string;
    lookback_hours?: number;
    min_events?: number;
    page?: number;
    page_size?: number;
  } = {},
  token?: string | null
): Promise<{ ok: boolean; status: number; data?: ActiveAlertsResponse; error?: string }> {
  const search = new URLSearchParams();
  if (params.district_code) search.set('district_code', params.district_code);
  if (params.lookback_hours) search.set('lookback_hours', String(params.lookback_hours));
  if (params.min_events) search.set('min_events', String(params.min_events));
  if (params.page) search.set('page', String(params.page));
  if (params.page_size) search.set('page_size', String(params.page_size));

  const qs = search.toString();
  const res = await fetch(`/api/v1/alerts/active${qs ? `?${qs}` : ''}`, {
    method: 'GET',
    headers: buildAuthHeaders(token),
    credentials: 'same-origin',
    cache: 'no-store',
  });

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    return {
      ok: false,
      status: res.status,
      error: body?.detail || body?.message || `Failed to load active alerts (${res.status})`,
    };
  }
  return { ok: true, status: res.status, data: body as ActiveAlertsResponse };
}

export async function fetchRebuttalFeedbackLoop(
  params: {
    district_code?: string;
    page?: number;
    page_size?: number;
  } = {},
  token?: string | null
): Promise<{ ok: boolean; status: number; data?: RebuttalFeedbackResponse; error?: string }> {
  const search = new URLSearchParams();
  if (params.district_code) search.set('district_code', params.district_code);
  if (params.page) search.set('page', String(params.page));
  if (params.page_size) search.set('page_size', String(params.page_size));

  const qs = search.toString();
  const res = await fetch(`/api/v1/hermes/feedback-loop${qs ? `?${qs}` : ''}`, {
    method: 'GET',
    headers: buildAuthHeaders(token),
    credentials: 'same-origin',
    cache: 'no-store',
  });

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    return {
      ok: false,
      status: res.status,
      error: body?.detail || body?.message || `Failed to load feedback loop (${res.status})`,
    };
  }
  return { ok: true, status: res.status, data: body as RebuttalFeedbackResponse };
}

export async function submitPrintClipping(
  payload: PrintClippingRequestPayload,
  token?: string | null
): Promise<{ ok: boolean; status: number; data?: PrintClippingResponse; error?: string }> {
  const res = await fetch('/api/v1/ingestion/print-clipping', {
    method: 'POST',
    headers: buildAuthHeaders(token, { 'Content-Type': 'application/json' }),
    credentials: 'same-origin',
    body: JSON.stringify(payload),
  });

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    return {
      ok: false,
      status: res.status,
      error: body?.detail || body?.message || `Print clipping submission failed (${res.status})`,
    };
  }
  return { ok: true, status: res.status, data: body as PrintClippingResponse };
}

export async function fetchStgnnRiskForecast(
  params: { district_code?: string } = {},
  token?: string | null
): Promise<{ ok: boolean; status: number; data?: StgnnForecastResponse; error?: string }> {
  const search = new URLSearchParams();
  if (params.district_code) search.set('district_code', params.district_code);

  const qs = search.toString();
  const res = await fetch(`/api/v1/predictive/stgnn${qs ? `?${qs}` : ''}`, {
    method: 'GET',
    headers: buildAuthHeaders(token),
    credentials: 'same-origin',
    cache: 'no-store',
  });

  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    return {
      ok: false,
      status: res.status,
      error: body?.detail || body?.message || `Failed to load STGNN risk forecast (${res.status})`,
    };
  }
  return { ok: true, status: res.status, data: body as StgnnForecastResponse };
}
