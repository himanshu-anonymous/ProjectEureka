// Department press briefs (no '@/' aliases so Node --experimental-strip-types tests can import directly).

import { ApiError, apiRequest, apiRequestRaw } from './client.ts';

export type BriefPeriod = 'daily' | 'weekly';
export type BriefStatus = 'draft' | 'approved' | 'rejected';
export type Language = 'en' | 'mr';

export interface BriefSummary {
  id: string;
  department_code: string;
  department_en: string;
  department_mr: string;
  period: BriefPeriod;
  start_date: string;
  end_date: string;
  status: BriefStatus;
  reviewed_by: string | null;
  reviewed_at: string | null;
}

export interface BriefList {
  enabled: boolean;
  items: BriefSummary[];
  page: number;
  has_next: boolean;
  can_draft: boolean;
  departments: Array<{ code: string; en: string; mr: string }>;
}

export interface BriefStory {
  id: string;
  title: string;
  date: string;
  district_code: string | null;
  outlet: string | null;
  source_url: string | null;
  tone: 'negative' | 'neutral' | 'positive' | '';
  verified: boolean;
}

export interface BriefSentence {
  key: string;
  numbers: Record<string, number>;
  template: Record<Language, string>;
  links: Record<string, string[]>;
}

export interface Brief extends BriefSummary {
  review_note: string | null;
  can_review: boolean;
  districts: Record<string, Record<Language, string>>;
  content: {
    start: string;
    end: string;
    collected_until: string;
    totals: { total: number; untagged_in_period: number };
    districts: Array<{ district_code: string; total: number; negative: number }>;
    worst: BriefStory[];
    best: BriefStory[];
    outlets: Array<{ name: string; total: number }>;
    sentences: BriefSentence[];
    stories: BriefStory[];
  };
}

export interface BriefFilters {
  period?: BriefPeriod | '';
  department?: string;
  status?: BriefStatus | '';
  page?: number;
}

export interface DraftOutcome {
  drafted: boolean;
  id: string | null;
  reason: 'untagged' | 'no_stories' | 'reviewed' | null;
  untagged?: number;
  collected?: number;
}

const BASE = '/api/v1/briefs';
/** Drafting reads two periods of news, so it gets as long as the proxy waits. */
const DRAFT_TIMEOUT_MS = 20_000;

export const getBriefs = (filters: BriefFilters = {}) => apiRequest<BriefList>(BASE, { query: { ...filters } });

export const getBrief = (id: string) => apiRequest<Brief>(`${BASE}/${encodeURIComponent(id)}`);

/** `seen` is the collected_until of the draft on screen, so a refreshed draft is not approved unread. */
export const reviewBrief = (id: string, decision: 'approve' | 'reject', note: string, seen: string) =>
  apiRequest<Brief>(`${BASE}/${encodeURIComponent(id)}/review`, { method: 'POST', body: { decision, note, seen } });

export const draftBrief = (department_code: string, period: BriefPeriod) =>
  apiRequest<DraftOutcome>(`${BASE}/draft`, { method: 'POST', body: { department_code, period }, timeoutMs: DRAFT_TIMEOUT_MS });

export async function getBriefText(id: string, lang: Language): Promise<string> {
  const response = await apiRequestRaw(`${BASE}/${encodeURIComponent(id)}/text`, { query: { lang } });
  const text = await response.text();
  if (!response.ok) throw new ApiError('The text of this brief is unavailable.', { status: response.status });
  return text;
}
