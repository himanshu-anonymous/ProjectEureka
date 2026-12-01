import { buildPublicApiUrl } from './endpoints';

/**
 * Standardized error raised by the shared API client when an HTTP response fails
 * or a network/timeout error occurs.
 */
export class ApiClientError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(message: string, status = 500, data?: unknown) {
    super(message);
    this.name = 'ApiClientError';
    this.status = status;
    this.data = data;
  }
}

export interface ApiRequestOptions extends Omit<RequestInit, 'body' | 'headers'> {
  query?: Record<string, string | number | boolean | null | undefined>;
  body?: unknown;
  headers?: Record<string, string>;
  token?: string | null;
  timeoutMs?: number;
}

function extractErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    if (typeof record.error === 'string' && record.error.trim()) return record.error;
    if (typeof record.detail === 'string' && record.detail.trim()) return record.detail;
    if (typeof record.message === 'string' && record.message.trim()) return record.message;
  }
  return `Request failed with status ${status}`;
}

async function parseResponseBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return response.json().catch(() => null);
  }
  const text = await response.text().catch(() => '');
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/**
 * Low-level shared fetch wrapper handling base URL resolution, query serialization,
 * Bearer auth headers, JSON request encoding, and timeout abort signals.
 */
export async function apiFetchRaw(
  path: string,
  options: ApiRequestOptions = {}
): Promise<Response> {
  const { query, body, headers = {}, token, timeoutMs, signal, ...rest } = options;
  const targetUrl = buildPublicApiUrl(path, query);

  const requestHeaders: Record<string, string> = {
    Accept: 'application/json',
    ...headers,
  };

  if (token) {
    requestHeaders['Authorization'] = `Bearer ${token}`;
  }

  let encodedBody: BodyInit | undefined;
  if (body !== undefined) {
    if (
      typeof body === 'string' ||
      body instanceof FormData ||
      body instanceof URLSearchParams ||
      body instanceof Blob
    ) {
      encodedBody = body;
    } else {
      requestHeaders['Content-Type'] = requestHeaders['Content-Type'] || 'application/json';
      encodedBody = JSON.stringify(body);
    }
  }

  let effectiveSignal = signal ?? undefined;
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  if (!effectiveSignal && timeoutMs && timeoutMs > 0) {
    const controller = new AbortController();
    timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    effectiveSignal = controller.signal;
  }

  try {
    return await fetch(targetUrl, {
      ...rest,
      headers: requestHeaders,
      body: encodedBody,
      signal: effectiveSignal,
    });
  } catch (error: unknown) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw new ApiClientError('Request timed out', 408);
    }
    const message = error instanceof Error ? error.message : 'Network error';
    throw new ApiClientError(message, 0, error);
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}

/**
 * Executes an API request and returns the parsed JSON response or throws `ApiClientError`.
 */
export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<T> {
  const response = await apiFetchRaw(path, options);
  const payload = await parseResponseBody(response);

  if (!response.ok) {
    throw new ApiClientError(extractErrorMessage(payload, response.status), response.status, payload);
  }

  return payload as T;
}

export function getJson<T>(
  path: string,
  options: Omit<ApiRequestOptions, 'method' | 'body'> = {}
): Promise<T> {
  return apiRequest<T>(path, { ...options, method: 'GET' });
}

export function postJson<T>(
  path: string,
  body?: unknown,
  options: Omit<ApiRequestOptions, 'method' | 'body'> = {}
): Promise<T> {
  return apiRequest<T>(path, { ...options, method: 'POST', body });
}

export function deleteJson<T>(
  path: string,
  options: Omit<ApiRequestOptions, 'method'> = {}
): Promise<T> {
  return apiRequest<T>(path, { ...options, method: 'DELETE' });
}

