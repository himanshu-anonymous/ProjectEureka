import { apiRequest } from './client.ts';

export interface ToneCounts {
  total: number;
  negative: number;
  neutral: number;
  positive: number;
}

export interface DepartmentCoverage extends ToneCounts {
  code: string;
  name_en: string;
  name_mr: string;
  /** False when too few stories have a tone to give a share. */
  enough: boolean;
  negative_share: number | null;
  previous_negative_share: number | null;
  schemes: { code: string; name_en: string; name_mr: string; total: number }[];
}

export interface CoveragePeriod {
  start: string;
  end: string;
  as_of: string;
  tagging_enabled: boolean;
  tagged: number;
  untagged: number;
  previous_untagged: number;
  unknown: number;
}

export interface DepartmentList extends CoveragePeriod {
  departments: DepartmentCoverage[];
}

export interface DepartmentStory {
  id: string;
  title: string;
  date: string;
  district_code: string | null;
  source_url: string | null;
  outlet: string | null;
  tone: 'negative' | 'neutral' | 'positive' | '';
  verified: boolean;
}

export interface DepartmentDetail extends CoveragePeriod, DepartmentCoverage {
  by_day: (ToneCounts & { day: string })[];
  stories: DepartmentStory[];
}

const TIMEOUT_MS = 20_000;

export function getDepartments(days: number): Promise<DepartmentList> {
  return apiRequest<DepartmentList>('/api/v1/departments', { query: { days }, timeoutMs: TIMEOUT_MS });
}

export function getDepartment(code: string, days: number): Promise<DepartmentDetail> {
  return apiRequest<DepartmentDetail>(`/api/v1/departments/${encodeURIComponent(code)}`, { query: { days }, timeoutMs: TIMEOUT_MS });
}

/** Percentage points the negative share moved, or null when either period has too little data. */
export function changeInShare(item: Pick<DepartmentCoverage, 'negative_share' | 'previous_negative_share'>): number | null {
  if (item.negative_share === null || item.previous_negative_share === null) return null;
  return Math.round((item.negative_share - item.previous_negative_share) * 100);
}
