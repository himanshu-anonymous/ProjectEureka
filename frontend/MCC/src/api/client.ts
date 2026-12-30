// Centralized HTTP API client (no '@/' aliases so Node --experimental-strip-types tests can import directly).

export interface ApiRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  headers?: Record<string, string>;
  token?: string | null;
  credentials?: RequestCredentials;
  cache?: RequestCache;
  timeoutMs?: number;
  retries?: number;
  retryDelayMs?: number;
  signal?: AbortSignal;
}

export interface ApiSafeResult<T> {
  ok: boolean;
  status: number;
  data?: T;
  error?: string;
  isNetworkError?: boolean;
}

export class ApiError extends Error {
  readonly status: number;
  readonly payload: unknown;
  readonly isNetworkError: boolean;
  readonly isTimeout: boolean;

  constructor(
    message: string,
    options: {
      status?: number;
      payload?: unknown;
      isNetworkError?: boolean;
      isTimeout?: boolean;
    } = {}
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = options.status ?? 0;
    this.payload = options.payload ?? null;
    this.isNetworkError = Boolean(options.isNetworkError);
    this.isTimeout = Boolean(options.isTimeout);
  }
}

const DEFAULT_TIMEOUT_MS = 10_000;
/** The district proxy waits up to 16 s for the backend report. */
export const DISTRICT_FEED_TIMEOUT_MS = 20_000;
const RETRYABLE_STATUSES = new Set([502, 503, 504]);

export function getApiBaseUrl(): string {
  // Client API helpers target same-origin Next.js /api proxy routes unless explicitly overridden.
  // Server-only BACKEND_URL / FASTAPI_BACKEND_URL belong strictly in src/lib/districtSectionClient.ts.
  if (typeof process !== 'undefined' && process.env) {
    const publicBase = (process.env.NEXT_PUBLIC_API_BASE_URL || '').trim();
    if (publicBase) {
      return publicBase.replace(/\/$/, '');
    }
  }
  return '';
}

export function buildApiUrl(
  path: string,
  query?: Record<string, string | number | boolean | null | undefined>,
  baseUrlOverride?: string
): string {
  const base = (baseUrlOverride !== undefined ? baseUrlOverride : getApiBaseUrl()).replace(/\/$/, '');
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const fullPath = `${base}${normalizedPath}`;

  if (!query) return fullPath;
  const params = new URLSearchParams();
  for (const [key, val] of Object.entries(query)) {
    if (val !== undefined && val !== null && val !== '') {
      params.set(key, String(val));
    }
  }
  const qs = params.toString();
  return qs ? `${fullPath}?${qs}` : fullPath;
}

function buildHeaders(options: ApiRequestOptions, hasJsonBody: boolean): Record<string, string> {
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...options.headers,
  };
  if (hasJsonBody && !headers['Content-Type'] && !headers['content-type']) {
    headers['Content-Type'] = 'application/json';
  }
  if (options.token && !headers['Authorization'] && !headers['authorization']) {
    headers['Authorization'] = `Bearer ${options.token}`;
  }
  return headers;
}

function extractErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === 'object') {
    const rec = payload as Record<string, unknown>;
    if (typeof rec.detail === 'string' && rec.detail.trim()) return rec.detail;
    if (typeof rec.message === 'string' && rec.message.trim()) return rec.message;
    if (typeof rec.error === 'string' && rec.error.trim()) return rec.error;
  }
  if (status === 401) return 'Authentication required. Please sign in again.';
  if (status === 403) return 'You do not have permission to access this resource.';
  if (status === 404) return 'The requested resource was not found.';
  if (status >= 500) return `Server error (${status}). Please try again shortly.`;
  return `Request failed (${status}).`;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function composeSignal(timeoutMs: number, externalSignal?: AbortSignal): {
  signal: AbortSignal;
  cleanup: () => void;
  didTimeout: () => boolean;
} {
  const controller = new AbortController();
  let timedOut = false;

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  return {
    signal: controller.signal,
    didTimeout: () => timedOut,
    cleanup: () => {
      clearTimeout(timer);
      if (externalSignal) {
        externalSignal.removeEventListener('abort', onExternalAbort);
      }
    },
  };
}

export async function apiRequestRaw(
  path: string,
  options: ApiRequestOptions = {}
): Promise<Response> {
  const method = options.method ?? 'GET';
  const isForm = options.body instanceof FormData;
  const hasJsonBody = options.body !== undefined && typeof options.body !== 'string' && !isForm;
  const body =
    options.body === undefined
      ? undefined
      : typeof options.body === 'string' || isForm
      ? (options.body as BodyInit)
      : JSON.stringify(options.body);
  // Credentials and officer sessions belong only to the local Next.js proxy.
  const localOnly = path.startsWith('/api/auth/') || path.startsWith('/api/v1/auth/') ||
    options.token || options.headers?.Authorization || options.headers?.authorization;
  const url = buildApiUrl(path, options.query, localOnly ? '' : undefined);
  const headers = buildHeaders(options, hasJsonBody);
  const maxRetries = options.retries ?? (method === 'GET' ? 1 : 0);
  const retryDelayMs = options.retryDelayMs ?? 250;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;

  let lastError: unknown;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const { signal, cleanup, didTimeout } = composeSignal(timeoutMs, options.signal);
    try {
      const response = await fetch(url, {
        method,
        headers,
        body,
        credentials: options.credentials ?? 'same-origin',
        cache: options.cache ?? 'no-store',
        signal,
      });

      cleanup();

      if (RETRYABLE_STATUSES.has(response.status) && attempt < maxRetries && !options.signal?.aborted) {
        await sleep(retryDelayMs * (attempt + 1));
        continue;
      }

      return response;
    } catch (error) {
      cleanup();
      if (options.signal?.aborted && !didTimeout()) {
        throw error;
      }
      lastError = didTimeout()
        ? new ApiError('Request timed out. Please try again.', {
            status: 408,
            isNetworkError: true,
            isTimeout: true,
          })
        : new ApiError(
            error instanceof Error && error.message
              ? error.message
              : 'Network error. Please check your connection.',
            { status: 0, isNetworkError: true }
          );

      if (attempt < maxRetries) {
        await sleep(retryDelayMs * (attempt + 1));
        continue;
      }
    }
  }

  throw lastError instanceof ApiError
    ? lastError
    : new ApiError('Network request failed.', { status: 0, isNetworkError: true });
}

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<T> {
  const response = await apiRequestRaw(path, options);
  const text = await response.text().catch(() => '');
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { message: text };
    }
  }

  if (!response.ok) {
    throw new ApiError(extractErrorMessage(payload, response.status), {
      status: response.status,
      payload,
    });
  }

  return payload as T;
}

export async function apiSafe<T>(
  path: string,
  options: ApiRequestOptions = {},
  fallbackError?: string
): Promise<ApiSafeResult<T>> {
  try {
    const data = await apiRequest<T>(path, options);
    return { ok: true, status: 200, data };
  } catch (err) {
    if (err instanceof ApiError) {
      return {
        ok: false,
        status: err.status,
        error: err.message || fallbackError || 'Request failed.',
        isNetworkError: err.isNetworkError,
      };
    }
    return {
      ok: false,
      status: 0,
      error: err instanceof Error ? err.message : fallbackError || 'Request failed.',
      isNetworkError: true,
    };
  }
}
