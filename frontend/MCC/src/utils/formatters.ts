// Shared pure formatting utilities (no '@/' path aliases so Node strip-types tests can import directly).

const DEFAULT_FALLBACK = '—';

export function formatNumber(
  value: number | string | null | undefined,
  options?: Intl.NumberFormatOptions,
  locale: string = 'en-IN'
): string {
  if (value === null || value === undefined || value === '') return DEFAULT_FALLBACK;
  const num = typeof value === 'string' ? Number(value) : value;
  if (!Number.isFinite(num)) return String(value);
  return new Intl.NumberFormat(locale, options).format(num);
}

export function formatFixed(
  value: number | null | undefined,
  decimals: number = 2,
  fallback: string = DEFAULT_FALLBACK
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return fallback;
  return value.toFixed(decimals);
}

export function formatPercent(
  value: number | null | undefined,
  decimals: number = 1,
  options?: { isRatio?: boolean; signed?: boolean }
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DEFAULT_FALLBACK;
  const scaled = options?.isRatio ? value * 100 : value;
  const prefix = options?.signed && scaled > 0 ? '+' : '';
  return `${prefix}${scaled.toFixed(decimals)}%`;
}

export function formatDelta(
  value: number | null | undefined,
  decimals: number = 3,
  fallback: string = 'n/a'
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return fallback;
  const prefix = value > 0 ? '+' : '';
  return `${prefix}${value.toFixed(decimals)}`;
}

export function formatDateTime(
  value: string | number | Date | null | undefined,
  locale: string = 'en-IN',
  options?: Intl.DateTimeFormatOptions
): string {
  if (value === null || value === undefined || value === '') return DEFAULT_FALLBACK;
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return DEFAULT_FALLBACK;
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
    ...options,
  }).format(date);
}

export function formatDurationHHMMSS(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(Number.isFinite(totalSeconds) ? totalSeconds : 0));
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export function formatDistrictLabel(districtIdOrName: string | null | undefined): string {
  if (!districtIdOrName) return 'Statewide';
  return districtIdOrName
    .split(/[-\s_]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(' ');
}

export function computeAttainmentPercent(actual: number, target: number): number {
  if (!Number.isFinite(actual) || !Number.isFinite(target) || target <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((actual / target) * 100)));
}
