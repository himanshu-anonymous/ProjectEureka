// Before and After: announcements and the press tone around them (no '@/' aliases for Node strip-types compatibility).

import { apiRequest } from './client.ts';

export interface ToneSide {
  start: string;
  end: string;
  total: number;
  toned: number;
  counts: { negative: number; neutral: number; positive: number };
  shares: { negative: number; neutral: number; positive: number } | null;
}

export interface Comparison {
  before: ToneSide;
  after: ToneSide;
  change_points: number | null;
  status: 'running' | 'not_enough_data' | 'better' | 'worse' | 'no_clear_change';
  reason: 'few' | 'untagged' | null;
  days_left: number | null;
}

export interface TrackedItem extends Comparison {
  id: string;
  title: string;
  announced_at: string;
  window_days: number;
  department_code: string | null;
  district_code: string | null;
  source_url: string | null;
  created_by: string;
  sample: boolean;
  can_remove: boolean;
  background: Comparison | null;
}

export interface Place {
  code: string;
  name_en: string;
  name_mr: string;
}

export interface Tracking {
  can_create: boolean;
  statewide: boolean;
  verified_only: boolean;
  districts: Place[];
  departments: Place[];
  items: TrackedItem[];
}

export interface NewAnnouncement {
  title: string;
  announced_at: string;
  window_days: number;
  department_code: string | null;
  district_code: string | null;
  source_url: string | null;
}

const URL = '/api/v1/tracking';

export const getTracking = () => apiRequest<Tracking>(URL, { timeoutMs: 20_000 });
export const addAnnouncement = (body: NewAnnouncement) => apiRequest<unknown>(URL, { method: 'POST', body });
export const removeAnnouncement = (id: string) => apiRequest<unknown>(`${URL}/${encodeURIComponent(id)}`, { method: 'DELETE' });
