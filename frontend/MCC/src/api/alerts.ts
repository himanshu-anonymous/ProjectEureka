// Stored alerts for the Notifications page. Titles and sentences are written by the screen from these numbers.
import { apiRequest } from './client.ts';

export interface StoredAlert {
  id: string;
  rule_id: string;
  severity: string;
  district_code: string | null;
  department_code: string | null;
  details: { negative?: number; total?: number; share?: number; ticket_id?: string; minutes_open?: number };
  first_seen_at: string;
  last_seen_at: string;
  closed_at: string | null;
  read: boolean;
}

export interface AlertInbox {
  enabled: boolean;
  unread: number;
  alerts: StoredAlert[];
}

export const getAlertInbox = (status: 'open' | 'all' = 'open') =>
  apiRequest<AlertInbox>('/api/v1/alerts/inbox', { query: { status } });

export const markAlertRead = (id: string) =>
  apiRequest<{ read: boolean }>(`/api/v1/alerts/inbox/${encodeURIComponent(id)}/read`, { method: 'POST' });

export const markAllAlertsRead = () => apiRequest<{ marked: number }>('/api/v1/alerts/inbox/read-all', { method: 'POST' });
