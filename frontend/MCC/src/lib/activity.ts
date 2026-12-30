// No '@/' path aliases here, so Node's test runner can import this file directly.
import { MAHARASHTRA_36_DISTRICTS, type DistrictCatalogEntry } from './liveEndpoints.ts';

export type Tone = 'negative' | 'neutral' | 'positive';

export interface ActivityHeadline {
  title: string;
  date: string;
  district_code: string | null;
  source_url: string | null;
  outlet: string | null;
  tone: Tone | '' | null;
  kind: 'news' | 'release';
  verified: boolean;
}

export interface DistrictActivity {
  district_code: string;
  name: string;
  releases: number;
  news: number;
  negative: number;
  positive: number;
}

export interface Activity {
  as_of: string;
  start: string;
  end: string;
  releases: number;
  news: number;
  unverified: number;
  tone: Record<Tone, number>;
  districts: DistrictActivity[];
  headlines: ActivityHeadline[];
}

const BY_CODE = new Map(MAHARASHTRA_36_DISTRICTS.map((district) => [district.code, district]));

export const districtOfCode = (code: string | null): DistrictCatalogEntry | undefined => (code ? BY_CODE.get(code) : undefined);

export const districtId = (name: string) => name.toLowerCase().replace(/\s+/g, '-');

export const activityCount = (row: DistrictActivity) => row.releases + row.news;

/** Districts by number of records, most first. Ties keep the official district order. */
export function rankByActivity(rows: DistrictActivity[], division = 'All Maharashtra'): DistrictActivity[] {
  return rows
    .filter((row) => division === 'All Maharashtra' || BY_CODE.get(row.district_code)?.division === division)
    .sort((a, b) => activityCount(b) - activityCount(a) || a.district_code.localeCompare(b.district_code));
}

const SHADES = ['#E2E8F0', '#BFDBFE', '#93C5FD', '#60A5FA', '#2563EB', '#1E3A8A'];

/** Blue shade for a count. Steps grow by multiples, so one very busy district does not hide the others. Grey means no records. */
export function activityShade(count: number, highest: number): string {
  if (!count || !highest) return SHADES[0];
  return SHADES[Math.max(1, Math.ceil((Math.log1p(count) / Math.log1p(highest)) * (SHADES.length - 1)))];
}

/** Headlines for the chosen district first, then the rest in date order. */
export function headlinesFor(headlines: ActivityHeadline[], selectedId?: string | null): ActivityHeadline[] {
  if (!selectedId || selectedId === 'all') return headlines;
  const chosen = (item: ActivityHeadline) => districtId(districtOfCode(item.district_code)?.name ?? '') === districtId(selectedId);
  return [...headlines.filter(chosen), ...headlines.filter((item) => !chosen(item))];
}
