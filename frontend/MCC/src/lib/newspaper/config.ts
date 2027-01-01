/**
 * Newspaper frontend integration configuration and default-disabled feature flags.
 *
 * Flags are strictly opt-in (`=== 'true'`) so existing NewspaperScreen mock behavior
 * and unenabled deployments remain dormant unless explicitly activated.
 */

export const NEWSPAPER_PROXY_BASE_PATH = '/api/newspaper';
export const NEWSPAPER_UPSTREAM_PREFIX = '/api/v1/newspaper';

/** Mirrors backend `DEFAULT_MAX_UPLOAD_BYTES` (100 MiB file limit). */
export const NEWSPAPER_MAX_UPLOAD_BYTES = 100 * 1024 * 1024;

/** Allows modest multipart boundary/form-field overhead above the 100 MiB file limit. */
export const NEWSPAPER_MAX_MULTIPART_BYTES = NEWSPAPER_MAX_UPLOAD_BYTES + 1 * 1024 * 1024;

export const NEWSPAPER_DEFAULT_TIMEOUT_MS = 30_000;
export const NEWSPAPER_UPLOAD_TIMEOUT_MS = 120_000;

/**
 * Runtime server-side flag controlling `/api/newspaper/[...path]` proxy activation.
 * Defaults to disabled (`false`). Reads dynamically on every request without rebuilds.
 */
export function isNewspaperServerEnabled(
  env: Readonly<Record<string, string | undefined>> = process.env
): boolean {
  return env.NEWSPAPER_INTEGRATION_ENABLED === 'true';
}

/**
 * Browser-visible flag for Phase 5B UI activation (mirrors `NEXT_PUBLIC_COPILOT_ENABLED`
 * naming convention, but strictly opt-in default-disabled).
 */
export function isNewspaperClientEnabled(override?: string | undefined): boolean {
  if (override !== undefined) {
    return override === 'true';
  }
  return process.env.NEXT_PUBLIC_NEWSPAPER_ENABLED === 'true';
}

/**
 * Server-only gate for the temporary Newspaper frontend-to-backend JWT bridge.
 *
 * Security invariants:
 * - Never exposed via `NEXT_PUBLIC_*`.
 * - Defaults to disabled (`false`).
 * - Strictly forbidden when `NODE_ENV !== 'development'` (including `production`,
 *   `staging`, `test`, or unset/unknown environments).
 * - `FASTAPI_JWT_SECRET` alone NEVER activates token bridging.
 */
export function isNewspaperDevAuthBridgeAllowed(
  env: Readonly<Record<string, string | undefined>> = process.env
): boolean {
  return (
    env.NODE_ENV === 'development' &&
    env.NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED === 'true'
  );
}

/** Strict lowercase/uppercase RFC UUID check used across proxy and client path validation. */
export const NEWSPAPER_UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Strict ISO calendar date check (`YYYY-MM-DD`). */
export const NEWSPAPER_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

export function isValidUuid(value: string): boolean {
  return NEWSPAPER_UUID_RE.test(value);
}

export function isValidIsoDate(value: string): boolean {
  if (!NEWSPAPER_DATE_RE.test(value)) {
    return false;
  }
  const [y, m, d] = value.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return (
    dt.getUTCFullYear() === y &&
    dt.getUTCMonth() === m - 1 &&
    dt.getUTCDate() === d
  );
}
