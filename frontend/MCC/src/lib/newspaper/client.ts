/**
 * Typed client for the authenticated same-origin Newspaper Next.js proxy (`/api/newspaper/*`).
 *
 * Guarantees:
 * - Zero `any`, exact Phase 4E request/response contracts.
 * - Unicode Marathi search preservation via `URLSearchParams`.
 * - Explicit boolean `false` preservation (`fuzzy=false`).
 * - Never appends tokens to URLs or query parameters.
 * - Never silently falls back to mock data on API failure.
 * - Never auto-retries upload or page-retry mutations.
 * - Supports `AbortSignal` cancellation and bounded timeouts.
 */

import {
  NEWSPAPER_DEFAULT_TIMEOUT_MS,
  NEWSPAPER_PROXY_BASE_PATH,
  NEWSPAPER_UPLOAD_TIMEOUT_MS,
  isValidIsoDate,
  isValidUuid,
} from './config';
import { NewspaperClientError } from './types';
import type {
  NewspaperAPIErrorDTO,
  NewspaperEditionDetailDTO,
  NewspaperEditionSummaryDTO,
  NewspaperImageVariant,
  NewspaperListEditionsParams,
  NewspaperListPagesParams,
  NewspaperPageImageResult,
  NewspaperPageMetadataDTO,
  NewspaperPageRetryResponseDTO,
  NewspaperPageTextDTO,
  NewspaperProcessingStatusDTO,
  NewspaperPublicationDTO,
  NewspaperSearchParams,
  NewspaperSearchResponseDTO,
  NewspaperUploadAcceptedDTO,
  NewspaperUploadRequest,
  NewspaperUploadResult,
} from './types';

export interface NewspaperRequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  headers?: Readonly<Record<string, string>>;
  basePath?: string;
  fetchImpl?: typeof fetch;
}

function normalizeBasePath(basePath?: string): string {
  const raw = (basePath ?? NEWSPAPER_PROXY_BASE_PATH).trim();
  if (!raw) {
    return NEWSPAPER_PROXY_BASE_PATH;
  }
  return raw.endsWith('/') ? raw.slice(0, -1) : raw;
}

function assertUuid(value: string, label: string): string {
  const trimmed = value.trim();
  if (!isValidUuid(trimmed)) {
    throw new NewspaperClientError({
      message: `Invalid ${label}: expected UUID format.`,
      status: 400,
      errorCode: 'INVALID_IDENTIFIER',
    });
  }
  return trimmed;
}

function assertOptionalDate(value: string | null | undefined, label: string): string | null {
  if (value === undefined || value === null || value.trim() === '') {
    return null;
  }
  const trimmed = value.trim();
  if (!isValidIsoDate(trimmed)) {
    throw new NewspaperClientError({
      message: `Invalid ${label}: expected YYYY-MM-DD format.`,
      status: 400,
      errorCode: 'VALIDATION_ERROR',
    });
  }
  return trimmed;
}

function appendStringParam(params: URLSearchParams, key: string, value: string | null | undefined): void {
  if (value !== undefined && value !== null) {
    const trimmed = value.trim();
    if (trimmed !== '') {
      params.set(key, trimmed);
    }
  }
}

function appendNumberParam(params: URLSearchParams, key: string, value: number | null | undefined): void {
  if (value !== undefined && value !== null && Number.isFinite(value)) {
    params.set(key, String(Math.trunc(value)));
  }
}

function buildUrl(
  basePath: string | undefined,
  subpath: string,
  params?: URLSearchParams
): string {
  const base = normalizeBasePath(basePath);
  const cleanSubpath = subpath.startsWith('/') ? subpath : `/${subpath}`;
  const query = params ? params.toString() : '';
  return query ? `${base}${cleanSubpath}?${query}` : `${base}${cleanSubpath}`;
}

function buildCombinedSignal(
  callerSignal: AbortSignal | undefined,
  timeoutMs: number
): { signal: AbortSignal; cleanup: () => void; didTimeout: () => boolean } {
  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = () => {
    controller.abort(callerSignal?.reason);
  };

  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort(callerSignal.reason);
    } else {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
    }
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort(new Error('Request timed out'));
  }, timeoutMs);

  const cleanup = () => {
    clearTimeout(timer);
    if (callerSignal) {
      callerSignal.removeEventListener('abort', onCallerAbort);
    }
  };

  return { signal: controller.signal, cleanup, didTimeout: () => timedOut };
}

function isErrorEnvelope(value: unknown): value is NewspaperAPIErrorDTO {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const obj = value as Record<string, unknown>;
  return (
    typeof obj.error_code === 'string' &&
    typeof obj.message === 'string' &&
    typeof obj.http_status === 'number'
  );
}

async function parseErrorResponse(response: Response): Promise<NewspaperClientError> {
  let errorCode = `HTTP_${response.status}`;
  let message = response.statusText || `Request failed with status ${response.status}.`;

  try {
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const payload: unknown = await response.json();
      if (isErrorEnvelope(payload)) {
        errorCode = payload.error_code;
        message = payload.message;
      } else if (typeof payload === 'object' && payload !== null && 'detail' in payload) {
        const detail = (payload as Record<string, unknown>).detail;
        if (typeof detail === 'string' && detail.trim()) {
          message = detail.trim();
        }
      }
    }
  } catch {
    // Keep sanitized fallback message when error body is unreadable or non-JSON.
  }

  const isRetryable = response.status === 502 || response.status === 503 || response.status === 504;
  return new NewspaperClientError({
    message,
    status: response.status,
    errorCode,
    isRetryable,
  });
}

async function executeFetch(
  url: string,
  init: RequestInit,
  options: NewspaperRequestOptions | undefined,
  defaultTimeoutMs: number,
  allowNetworkRetryHint: boolean
): Promise<Response> {
  const fetchFn = options?.fetchImpl ?? globalThis.fetch;
  const timeoutMs = options?.timeoutMs ?? defaultTimeoutMs;
  const { signal, cleanup, didTimeout } = buildCombinedSignal(options?.signal, timeoutMs);

  try {
    const response = await fetchFn(url, {
      ...init,
      credentials: 'same-origin',
      cache: 'no-store',
      signal,
    });
    return response;
  } catch (err: unknown) {
    if (didTimeout()) {
      throw new NewspaperClientError({
        message: 'Newspaper request timed out.',
        status: 504,
        errorCode: 'UPSTREAM_TIMEOUT',
        isTimeout: true,
        isRetryable: allowNetworkRetryHint,
      });
    }
    if (options?.signal?.aborted || (err instanceof Error && err.name === 'AbortError')) {
      throw new NewspaperClientError({
        message: 'Newspaper request was cancelled.',
        status: 0,
        errorCode: 'REQUEST_ABORTED',
        isAborted: true,
        isRetryable: false,
      });
    }
    throw new NewspaperClientError({
      message: 'Unable to reach the Newspaper service.',
      status: 0,
      errorCode: 'NETWORK_ERROR',
      isRetryable: allowNetworkRetryHint,
    });
  } finally {
    cleanup();
  }
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
  options: NewspaperRequestOptions | undefined,
  defaultTimeoutMs: number,
  allowNetworkRetryHint: boolean
): Promise<{ status: number; data: T }> {
  const headers = new Headers(options?.headers);
  if (init.headers) {
    new Headers(init.headers).forEach((val, key) => headers.set(key, val));
  }
  headers.set('Accept', 'application/json');

  const response = await executeFetch(
    url,
    { ...init, headers },
    options,
    defaultTimeoutMs,
    allowNetworkRetryHint
  );

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  try {
    const data = (await response.json()) as T;
    return { status: response.status, data };
  } catch {
    throw new NewspaperClientError({
      message: 'Invalid JSON response from Newspaper service.',
      status: response.status,
      errorCode: 'INVALID_RESPONSE',
      isRetryable: false,
    });
  }
}

function parseOptionalIntHeader(value: string | null): number | null {
  if (!value) {
    return null;
  }
  const parsed = Number.parseInt(value.trim(), 10);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
}

function stripEtagQuotes(etag: string | null): string | null {
  if (!etag) {
    return null;
  }
  const cleaned = etag.trim().replace(/^W\//i, '').replace(/^"(.*)"$/, '$1');
  return /^[0-9a-f]{64}$/i.test(cleaned) ? cleaned.toLowerCase() : null;
}

export interface NewspaperOperations {
  can_manage: boolean;
  sftp_enabled?: boolean;
  last_sftp_receipt?: string;
  last_upload?: string;
}

export async function getOperations(options?: NewspaperRequestOptions) {
  return (await requestJson<NewspaperOperations>(
    buildUrl(options?.basePath, '/operations'), { method: 'GET' }, options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS, true
  )).data;
}

/** 1. List active newspaper publications (`GET /api/newspaper/publications`). */
export async function listPublications(
  options?: NewspaperRequestOptions
): Promise<NewspaperPublicationDTO[]> {
  const url = buildUrl(options?.basePath, '/publications');
  const { data } = await requestJson<NewspaperPublicationDTO[]>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/** 2. List authorized newspaper editions (`GET /api/newspaper/editions`). */
export async function listEditions(
  params?: NewspaperListEditionsParams,
  options?: NewspaperRequestOptions
): Promise<NewspaperEditionSummaryDTO[]> {
  const query = new URLSearchParams();
  if (params) {
    appendStringParam(query, 'publication_code', params.publication_code);
    appendStringParam(query, 'edition_code', params.edition_code);
    appendStringParam(query, 'publish_date', assertOptionalDate(params.publish_date, 'publish_date'));
    appendStringParam(query, 'date_from', assertOptionalDate(params.date_from, 'date_from'));
    appendStringParam(query, 'date_to', assertOptionalDate(params.date_to, 'date_to'));
    appendNumberParam(query, 'limit', params.limit);
    appendNumberParam(query, 'offset', params.offset);
  }
  const url = buildUrl(options?.basePath, '/editions', query);
  const { data } = await requestJson<NewspaperEditionSummaryDTO[]>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/** 3. Get edition metadata and ordered page summaries (`GET /api/newspaper/editions/{edition_id}`). */
export async function getEditionDetails(
  editionId: string,
  options?: NewspaperRequestOptions
): Promise<NewspaperEditionDetailDTO> {
  const id = assertUuid(editionId, 'edition_id');
  const url = buildUrl(options?.basePath, `/editions/${encodeURIComponent(id)}`);
  const { data } = await requestJson<NewspaperEditionDetailDTO>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/** 4. Get edition processing progress (`GET /api/newspaper/editions/{edition_id}/status`). */
export async function getProcessingStatus(
  editionId: string,
  options?: NewspaperRequestOptions
): Promise<NewspaperProcessingStatusDTO> {
  const id = assertUuid(editionId, 'edition_id');
  const url = buildUrl(options?.basePath, `/editions/${encodeURIComponent(id)}/status`);
  const { data } = await requestJson<NewspaperProcessingStatusDTO>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/** 5. List ordered physical pages for an edition (`GET /api/newspaper/editions/{edition_id}/pages`). */
export async function listEditionPages(
  editionId: string,
  params?: NewspaperListPagesParams,
  options?: NewspaperRequestOptions
): Promise<NewspaperPageMetadataDTO[]> {
  const id = assertUuid(editionId, 'edition_id');
  const query = new URLSearchParams();
  if (params) {
    appendNumberParam(query, 'limit', params.limit);
    appendNumberParam(query, 'offset', params.offset);
  }
  const url = buildUrl(options?.basePath, `/editions/${encodeURIComponent(id)}/pages`, query);
  const { data } = await requestJson<NewspaperPageMetadataDTO[]>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/** 6. Get metadata for one newspaper page (`GET /api/newspaper/editions/{edition_id}/pages/{page_id}`). */
export async function getPageMetadata(
  editionId: string,
  pageId: string,
  options?: NewspaperRequestOptions
): Promise<NewspaperPageMetadataDTO> {
  const eId = assertUuid(editionId, 'edition_id');
  const pId = assertUuid(pageId, 'page_id');
  const url = buildUrl(
    options?.basePath,
    `/editions/${encodeURIComponent(eId)}/pages/${encodeURIComponent(pId)}`
  );
  const { data } = await requestJson<NewspaperPageMetadataDTO>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/**
 * Same-origin authenticated page image URL builder (contains zero tokens).
 * Suitable for `<img src={...}>` when authenticated via same-origin HttpOnly cookies.
 */
export function getPageImageUrl(
  editionId: string,
  pageId: string,
  basePath?: string,
  variant?: NewspaperImageVariant
): string {
  const eId = assertUuid(editionId, 'edition_id');
  const pId = assertUuid(pageId, 'page_id');
  const query = variant === 'preview' ? new URLSearchParams({ variant: 'preview' }) : undefined;
  return buildUrl(
    basePath,
    `/editions/${encodeURIComponent(eId)}/pages/${encodeURIComponent(pId)}/image`,
    query
  );
}

/** 7. Fetch authenticated page image bytes (`original` or `preview`) and metadata headers. */
export async function getPageImage(
  editionId: string,
  pageId: string,
  options?: NewspaperRequestOptions & { variant?: NewspaperImageVariant }
): Promise<NewspaperPageImageResult> {
  const requestedVariant: NewspaperImageVariant =
    options?.variant === 'preview' ? 'preview' : 'original';
  const url = getPageImageUrl(editionId, pageId, options?.basePath, requestedVariant);
  const headers = new Headers(options?.headers);
  headers.set('Accept', 'image/webp, image/png, image/jpeg, image/tiff, application/octet-stream');

  const response = await executeFetch(
    url,
    { method: 'GET', headers },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );

  if (!response.ok) {
    throw await parseErrorResponse(response);
  }

  const contentType = response.headers.get('content-type') || '';
  if (!contentType.toLowerCase().startsWith('image/')) {
    throw new NewspaperClientError({
      message: 'Unexpected non-image response from Newspaper image endpoint.',
      status: response.status,
      errorCode: 'INVALID_IMAGE_RESPONSE',
      isRetryable: false,
    });
  }

  const blob = await response.blob();
  const etag = response.headers.get('etag');
  const rawRep = (response.headers.get('x-image-representation') || '').trim().toLowerCase();
  const representation: NewspaperImageVariant =
    rawRep === 'preview' ? 'preview' : rawRep === 'original' ? 'original' : requestedVariant;
  const rawOrigSha = (response.headers.get('x-original-image-sha256') || '').trim().toLowerCase();
  const deliveredWidth = parseOptionalIntHeader(response.headers.get('x-image-width-px'));
  const deliveredHeight = parseOptionalIntHeader(response.headers.get('x-image-height-px'));
  const origWidth = parseOptionalIntHeader(response.headers.get('x-original-image-width-px'));
  const origHeight = parseOptionalIntHeader(response.headers.get('x-original-image-height-px'));
  const rawPreviewAvail = (response.headers.get('x-preview-available') || '').trim().toLowerCase();

  return {
    blob,
    contentType,
    contentLength: parseOptionalIntHeader(response.headers.get('content-length')),
    cacheControl: response.headers.get('cache-control'),
    etag,
    sha256: stripEtagQuotes(etag),
    xContentTypeOptions: response.headers.get('x-content-type-options'),
    physicalPageNumber: parseOptionalIntHeader(response.headers.get('x-physical-page-number')),
    imageWidthPx: deliveredWidth,
    imageHeightPx: deliveredHeight,
    representation,
    originalSha256: /^[0-9a-f]{64}$/.test(rawOrigSha)
      ? rawOrigSha
      : representation === 'original'
        ? stripEtagQuotes(etag)
        : null,
    originalWidthPx: origWidth ?? (representation === 'original' ? deliveredWidth : null),
    originalHeightPx: origHeight ?? (representation === 'original' ? deliveredHeight : null),
    previewAvailable: rawPreviewAvail === 'true' || representation === 'preview',
  };
}

/** 8. Retrieve extracted text and provenance for one page (`GET /api/newspaper/editions/{edition_id}/pages/{page_id}/text`). */
export async function getPageText(
  editionId: string,
  pageId: string,
  options?: NewspaperRequestOptions
): Promise<NewspaperPageTextDTO> {
  const eId = assertUuid(editionId, 'edition_id');
  const pId = assertUuid(pageId, 'page_id');
  const url = buildUrl(
    options?.basePath,
    `/editions/${encodeURIComponent(eId)}/pages/${encodeURIComponent(pId)}/text`
  );
  const { data } = await requestJson<NewspaperPageTextDTO>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/**
 * 9. Search authorized newspaper OCR text (`GET /api/newspaper/search`).
 * Preserves Unicode Marathi strings, explicit `fuzzy=false`, and leaves archive
 * default date windowing strictly to the backend.
 */
export async function searchContent(
  params: NewspaperSearchParams,
  options?: NewspaperRequestOptions
): Promise<NewspaperSearchResponseDTO> {
  const trimmedQuery = params.q.trim();
  if (!trimmedQuery) {
    throw new NewspaperClientError({
      message: 'Search query cannot be empty.',
      status: 400,
      errorCode: 'VALIDATION_ERROR',
    });
  }

  const query = new URLSearchParams();
  query.set('q', trimmedQuery);
  appendStringParam(query, 'publication_code', params.publication_code);
  appendStringParam(query, 'edition_code', params.edition_code);
  if (params.edition_id !== undefined && params.edition_id !== null && params.edition_id.trim() !== '') {
    query.set('edition_id', assertUuid(params.edition_id, 'edition_id'));
  }
  appendStringParam(query, 'publish_date', assertOptionalDate(params.publish_date, 'publish_date'));
  appendStringParam(query, 'date_from', assertOptionalDate(params.date_from, 'date_from'));
  appendStringParam(query, 'date_to', assertOptionalDate(params.date_to, 'date_to'));
  appendNumberParam(query, 'physical_page_number', params.physical_page_number);
  // Explicitly preserve both `true` and `false` boolean values.
  if (params.fuzzy !== undefined) {
    query.set('fuzzy', params.fuzzy ? 'true' : 'false');
  }
  appendNumberParam(query, 'limit', params.limit);
  appendNumberParam(query, 'offset', params.offset);

  const url = buildUrl(options?.basePath, '/search', query);
  const { data } = await requestJson<NewspaperSearchResponseDTO>(
    url,
    { method: 'GET' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    true
  );
  return data;
}

/**
 * 10. Upload an authorized PDF or ZIP edition (`POST /api/newspaper/editions/upload`).
 * Returns `202` for newly queued editions and `200` for idempotent duplicates.
 * Never auto-retries on failure.
 */
export async function uploadEdition(
  input: NewspaperUploadRequest,
  options?: NewspaperRequestOptions
): Promise<NewspaperUploadResult> {
  const pubCode = input.publication_code.trim();
  const pubName = input.publication_name.trim();
  const edCode = input.edition_code.trim();
  const filename = input.filename.trim();
  const pubDate = assertOptionalDate(input.publish_date, 'publish_date');

  if (!pubCode || !pubName || !edCode || !filename || !pubDate) {
    throw new NewspaperClientError({
      message: 'publication_code, publication_name, edition_code, publish_date, and filename are required.',
      status: 400,
      errorCode: 'VALIDATION_ERROR',
    });
  }

  const formData = new FormData();
  formData.set('publication_code', pubCode);
  formData.set('publication_name', pubName);
  formData.set('edition_code', edCode);
  formData.set('publish_date', pubDate);
  if (input.process_after) formData.set('process_after', input.process_after);
  if (input.source_reference !== undefined && input.source_reference !== null && input.source_reference.trim() !== '') {
    formData.set('source_reference', input.source_reference.trim());
  }
  formData.set('file', input.file, filename);

  const url = buildUrl(options?.basePath, '/editions/upload');
  // Do NOT set Content-Type manually so fetch attaches the multipart boundary automatically.
  const { status, data } = await requestJson<NewspaperUploadAcceptedDTO>(
    url,
    { method: 'POST', body: formData },
    options,
    NEWSPAPER_UPLOAD_TIMEOUT_MS,
    false
  );

  return {
    httpStatus: status === 200 ? 200 : 202,
    data,
  };
}

/**
 * 11. Requeue one eligible failed newspaper page (`POST /api/newspaper/editions/{edition_id}/pages/{page_id}/retry`).
 * Never auto-retries on failure.
 */
export async function retryFailedPage(
  editionId: string,
  pageId: string,
  options?: NewspaperRequestOptions
): Promise<NewspaperPageRetryResponseDTO> {
  const eId = assertUuid(editionId, 'edition_id');
  const pId = assertUuid(pageId, 'page_id');
  const url = buildUrl(
    options?.basePath,
    `/editions/${encodeURIComponent(eId)}/pages/${encodeURIComponent(pId)}/retry`
  );
  const { data } = await requestJson<NewspaperPageRetryResponseDTO>(
    url,
    { method: 'POST' },
    options,
    NEWSPAPER_DEFAULT_TIMEOUT_MS,
    false
  );
  return data;
}
