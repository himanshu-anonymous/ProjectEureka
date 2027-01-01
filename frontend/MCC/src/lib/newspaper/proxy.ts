/**
 * Pure, fail-closed server-side proxy core for `/api/newspaper/[...path]`.
 *
 * Security invariants:
 * - Strictly feature-gated (`NEWSPAPER_INTEGRATION_ENABLED === 'true'`, default disabled).
 * - Explicit allowlist of Newspaper `(method, path)` routes (static `editions/upload`
 *   matched before dynamic `editions/{uuid}`). Rejects arbitrary paths, traversal, and methods.
 * - Never defaults to `admin`, never trusts unsigned `maha_auth_user`, never hardcodes JWT secrets,
 *   and never calls unauthenticated dev token minting (`/api/v1/auth/token`).
 * - Rejects tokens in URL query parameters (`token`, `access_token`, `jwt`, `auth`).
 * - Enforces same-origin check (`Origin` or `Referer`) on cookie-authenticated `POST` requests.
 * - Forwards only minimal allowlisted headers upstream with `redirect: 'error'`.
 * - Streams binary image responses directly (no Base64/JSON wrapping) while enforcing
 *   `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.
 * - Streams multipart upload bodies through a byte-counting `TransformStream` cap (never buffers
 *   unbounded payloads in memory).
 */

import {
  NEWSPAPER_DEFAULT_TIMEOUT_MS,
  NEWSPAPER_MAX_MULTIPART_BYTES,
  NEWSPAPER_UPLOAD_TIMEOUT_MS,
  NEWSPAPER_UPSTREAM_PREFIX,
  isNewspaperDevAuthBridgeAllowed,
  isNewspaperServerEnabled,
  isValidUuid,
} from './config';
import type { NewspaperAPIErrorDTO } from './types';

export type NewspaperRouteKind =
  | 'operations'
  | 'publications'
  | 'editions'
  | 'edition_upload'
  | 'edition_detail'
  | 'edition_status'
  | 'edition_pages'
  | 'page_metadata'
  | 'page_image'
  | 'page_text'
  | 'search'
  | 'page_retry';

export interface MatchedNewspaperRoute {
  kind: NewspaperRouteKind;
  upstreamPath: string;
  allowedMethods: readonly string[];
  allowedQueryParams: ReadonlySet<string>;
}

export interface VerifiedFrontendOfficer {
  username?: string;
  role?: string;
  district?: string;
  division?: string;
}

export interface FrontendTokenVerificationResult {
  valid: boolean;
  user?: VerifiedFrontendOfficer;
}

export interface NewspaperProxyDeps {
  resolveBackendEndpoint: (upstreamPath: string) => URL;
  verifyFrontendToken: (token: string) => Promise<FrontendTokenVerificationResult>;
  lookupDistrictCode: (districtName: string) => string | null;
  signBackendToken?: (claims: {
    sub: string;
    role: 'DG State Admin' | 'District Collector' | 'DIO Desk';
    district_code: string | null;
  }) => Promise<string>;
  isEnabled?: () => boolean;
  isDevAuthBridgeAllowed?: () => boolean;
  getFastApiJwtSecret?: () => string | undefined;
  fetchImpl?: typeof fetch;
  maxMultipartBytes?: number;
  readTimeoutMs?: number;
  uploadTimeoutMs?: number;
}

export interface CookieReader {
  get(name: string): { value: string } | undefined;
}

export interface ProxyRequestLike {
  method: string;
  url: string;
  headers: Headers;
  body: ReadableStream<Uint8Array> | null;
  signal: AbortSignal;
  cookies?: CookieReader;
}

export interface ProxyRouteContextLike {
  params: Promise<{ path?: string[] }> | { path?: string[] };
}

const EMPTY_QUERY_SET: ReadonlySet<string> = new Set();
const EDITIONS_QUERY_PARAMS: ReadonlySet<string> = new Set([
  'publication_code',
  'edition_code',
  'publish_date',
  'date_from',
  'date_to',
  'limit',
  'offset',
]);
const PAGES_QUERY_PARAMS: ReadonlySet<string> = new Set(['limit', 'offset']);
const IMAGE_QUERY_PARAMS: ReadonlySet<string> = new Set(['variant']);
const SEARCH_QUERY_PARAMS: ReadonlySet<string> = new Set([
  'q',
  'publication_code',
  'edition_code',
  'edition_id',
  'publish_date',
  'date_from',
  'date_to',
  'physical_page_number',
  'fuzzy',
  'limit',
  'offset',
]);

const FORBIDDEN_QUERY_PARAM_NAMES: ReadonlySet<string> = new Set([
  'token',
  'access_token',
  'jwt',
  'auth',
  'authorization',
  'bearer',
]);

const SAFE_IMAGE_RESPONSE_HEADERS = [
  'content-type',
  'etag',
  'x-physical-page-number',
  'x-image-width-px',
  'x-image-height-px',
  'x-image-representation',
  'x-original-image-sha256',
  'x-original-image-width-px',
  'x-original-image-height-px',
  'x-preview-available',
] as const;

const STRICT_ROLE_MAP: Readonly<Record<string, 'DG State Admin' | 'District Collector' | 'DIO Desk'>> = {
  dg_admin: 'DG State Admin',
  collector: 'District Collector',
  dio_desk: 'DIO Desk',
};

const STRICT_DISTRICT_CODE_RE = /^MH-(0[1-9]|[12]\d|3[0-6])$/i;

class BodyLimitExceededError extends Error {
  constructor() {
    super('Upload payload exceeds maximum allowed size.');
    this.name = 'BodyLimitExceededError';
  }
}

function errorResponse(
  errorCode: string,
  message: string,
  httpStatus: number,
  extraHeaders?: Record<string, string>
): Response {
  const body: NewspaperAPIErrorDTO = {
    error_code: errorCode,
    message,
    http_status: httpStatus,
  };
  const headers = new Headers({
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  if (extraHeaders) {
    for (const [k, v] of Object.entries(extraHeaders)) {
      headers.set(k, v);
    }
  }
  return new Response(JSON.stringify(body), { status: httpStatus, headers });
}

function parseCookieHeader(headerValue: string | null): Map<string, string> {
  const out = new Map<string, string>();
  if (!headerValue) {
    return out;
  }
  for (const part of headerValue.split(';')) {
    const eq = part.indexOf('=');
    if (eq <= 0) {
      continue;
    }
    const name = part.slice(0, eq).trim();
    const rawVal = part.slice(eq + 1).trim();
    if (!name || out.has(name)) {
      continue;
    }
    try {
      out.set(name, decodeURIComponent(rawVal));
    } catch {
      out.set(name, rawVal);
    }
  }
  return out;
}

function readCookie(request: ProxyRequestLike, name: string): string | undefined {
  const direct = request.cookies?.get(name)?.value;
  if (direct !== undefined) {
    return direct;
  }
  return parseCookieHeader(request.headers.get('cookie')).get(name);
}

function isUnsafeSegment(segment: string): boolean {
  if (!segment || segment === '.' || segment === '..') {
    return true;
  }
  if (segment.includes('/') || segment.includes('\\') || segment.includes('\0')) {
    return true;
  }
  if (/%(?:2f|5c|00)/i.test(segment)) {
    return true;
  }
  return /[\u0000-\u001f\u007f]/.test(segment);
}

/**
 * Resolves a catch-all path array strictly against the 11 Phase 4E endpoints.
 * Returns `null` for any unknown or unsafe path (caller returns `404`).
 */
export function matchNewspaperRoute(segments: readonly string[]): MatchedNewspaperRoute | null {
  if (segments.length === 0 || segments.some(isUnsafeSegment)) {
    return null;
  }

  const [s0, s1, s2, s3, s4] = segments;

  if (segments.length === 1 && (s0 === 'publications' || s0 === 'operations')) {
    return {
      kind: s0,
      upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/${s0}`,
      allowedMethods: ['GET'],
      allowedQueryParams: EMPTY_QUERY_SET,
    };
  }

  if (segments.length === 1 && s0 === 'search') {
    return {
      kind: 'search',
      upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/search`,
      allowedMethods: ['GET'],
      allowedQueryParams: SEARCH_QUERY_PARAMS,
    };
  }

  if (segments.length === 1 && s0 === 'editions') {
    return {
      kind: 'editions',
      upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions`,
      allowedMethods: ['GET'],
      allowedQueryParams: EDITIONS_QUERY_PARAMS,
    };
  }

  // Static `/editions/upload` MUST match before dynamic `/editions/{edition_id}`.
  if (segments.length === 2 && s0 === 'editions' && s1 === 'upload') {
    return {
      kind: 'edition_upload',
      upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/upload`,
      allowedMethods: ['POST'],
      allowedQueryParams: EMPTY_QUERY_SET,
    };
  }

  if (s0 === 'editions' && s1 && isValidUuid(s1)) {
    const editionId = s1.toLowerCase();
    if (segments.length === 2) {
      return {
        kind: 'edition_detail',
        upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}`,
        allowedMethods: ['GET'],
        allowedQueryParams: EMPTY_QUERY_SET,
      };
    }
    if (segments.length === 3 && s2 === 'status') {
      return {
        kind: 'edition_status',
        upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/status`,
        allowedMethods: ['GET'],
        allowedQueryParams: EMPTY_QUERY_SET,
      };
    }
    if (segments.length === 3 && s2 === 'pages') {
      return {
        kind: 'edition_pages',
        upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/pages`,
        allowedMethods: ['GET'],
        allowedQueryParams: PAGES_QUERY_PARAMS,
      };
    }
    if (segments.length >= 4 && s2 === 'pages' && s3 && isValidUuid(s3)) {
      const pageId = s3.toLowerCase();
      if (segments.length === 4) {
        return {
          kind: 'page_metadata',
          upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/pages/${pageId}`,
          allowedMethods: ['GET'],
          allowedQueryParams: EMPTY_QUERY_SET,
        };
      }
      if (segments.length === 5 && s4 === 'image') {
        return {
          kind: 'page_image',
          upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/pages/${pageId}/image`,
          allowedMethods: ['GET'],
          allowedQueryParams: IMAGE_QUERY_PARAMS,
        };
      }
      if (segments.length === 5 && s4 === 'text') {
        return {
          kind: 'page_text',
          upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/pages/${pageId}/text`,
          allowedMethods: ['GET'],
          allowedQueryParams: EMPTY_QUERY_SET,
        };
      }
      if (segments.length === 5 && s4 === 'retry') {
        return {
          kind: 'page_retry',
          upstreamPath: `${NEWSPAPER_UPSTREAM_PREFIX}/editions/${editionId}/pages/${pageId}/retry`,
          allowedMethods: ['POST'],
          allowedQueryParams: EMPTY_QUERY_SET,
        };
      }
    }
  }

  return null;
}

function getExpectedOrigin(request: ProxyRequestLike): string | null {
  const fwdHost = request.headers.get('x-forwarded-host')?.split(',')[0]?.trim();
  const host = fwdHost || request.headers.get('host')?.trim();
  if (host) {
    let proto = request.headers.get('x-forwarded-proto')?.split(',')[0]?.trim().toLowerCase();
    if (proto !== 'http' && proto !== 'https') {
      try {
        const parsed = new URL(request.url);
        proto = parsed.protocol === 'https:' ? 'https' : 'http';
      } catch {
        proto = 'http';
      }
    }
    return `${proto}://${host}`.toLowerCase();
  }
  try {
    return new URL(request.url).origin.toLowerCase();
  } catch {
    return null;
  }
}

function verifySameOriginForCookiePost(request: ProxyRequestLike): boolean {
  const expected = getExpectedOrigin(request);
  if (!expected) {
    return false;
  }

  const originHeader = request.headers.get('origin')?.trim();
  if (originHeader) {
    try {
      return new URL(originHeader).origin.toLowerCase() === expected;
    } catch {
      return false;
    }
  }

  const refererHeader = request.headers.get('referer')?.trim();
  if (refererHeader) {
    try {
      return new URL(refererHeader).origin.toLowerCase() === expected;
    } catch {
      return false;
    }
  }

  return false;
}

function resolveStrictDistrictCode(
  rawDistrict: string | undefined,
  lookupDistrictCode: (districtName: string) => string | null
): string | null {
  if (!rawDistrict) {
    return null;
  }
  const trimmed = rawDistrict.trim();
  if (!trimmed || trimmed.toLowerCase() === 'all' || trimmed.toLowerCase() === 'mumbai') {
    // Reject ambiguous bare "Mumbai" (cannot distinguish MH-01 City vs MH-02 Suburban).
    return null;
  }
  if (STRICT_DISTRICT_CODE_RE.test(trimmed)) {
    return trimmed.toUpperCase();
  }
  const resolved = lookupDistrictCode(trimmed);
  if (resolved && STRICT_DISTRICT_CODE_RE.test(resolved)) {
    return resolved.toUpperCase();
  }
  return null;
}

async function resolveUpstreamBearerToken(
  request: ProxyRequestLike,
  deps: NewspaperProxyDeps
): Promise<{ token: string; authViaCookie: boolean } | Response> {
  const authHeader = request.headers.get('authorization');
  const bearerMatch = authHeader ? /^Bearer\s+(.+)$/i.exec(authHeader.trim()) : null;
  const bearerToken = bearerMatch ? bearerMatch[1].trim() : null;

  const backendCookie = readCookie(request, 'maha_backend_token')?.trim() || null;
  const frontendCookie = readCookie(request, 'maha_auth_token')?.trim() || null;

  if (authHeader && !bearerToken) {
    return errorResponse('UNAUTHORIZED', 'Invalid Authorization header format.', 401);
  }

  // Case 1: Caller sent an explicit `Authorization: Bearer ...` header.
  if (bearerToken) {
    const verification = await deps.verifyFrontendToken(bearerToken);
    if (verification.valid && verification.user) {
      if (backendCookie) {
        return { token: backendCookie, authViaCookie: false };
      }
      return bridgeVerifiedOfficer(verification.user, deps, false);
    }
    // Forward non-frontend Bearer token strictly to allowlisted FastAPI endpoint;
    // FastAPI `get_current_user` cryptographically verifies or rejects with 401.
    return { token: bearerToken, authViaCookie: false };
  }

  // Case 2: Caller authenticated via same-origin HttpOnly `maha_auth_token` cookie.
  if (frontendCookie) {
    const verification = await deps.verifyFrontendToken(frontendCookie);
    if (!verification.valid || !verification.user) {
      return errorResponse('UNAUTHORIZED', 'Session token is invalid or expired.', 401);
    }
    if (backendCookie) {
      return { token: backendCookie, authViaCookie: true };
    }
    return bridgeVerifiedOfficer(verification.user, deps, true);
  }

  // Case 3: Caller authenticated via existing `maha_backend_token` HttpOnly cookie.
  if (backendCookie) {
    return { token: backendCookie, authViaCookie: true };
  }

  // Fail closed: NEVER trust unsigned `maha_auth_user` cookie or default to `admin`.
  return errorResponse('UNAUTHORIZED', 'Authentication required.', 401);
}

async function bridgeVerifiedOfficer(
  officer: VerifiedFrontendOfficer,
  deps: NewspaperProxyDeps,
  authViaCookie: boolean
): Promise<{ token: string; authViaCookie: boolean } | Response> {
  const bridgeAllowed = deps.isDevAuthBridgeAllowed
    ? deps.isDevAuthBridgeAllowed()
    : isNewspaperDevAuthBridgeAllowed();
  if (!bridgeAllowed) {
    return errorResponse(
      'BACKEND_AUTH_UNAVAILABLE',
      'Newspaper backend session bridge is disabled. Provide a valid backend session token.',
      401
    );
  }

  const secret = (deps.getFastApiJwtSecret ? deps.getFastApiJwtSecret() : process.env.FASTAPI_JWT_SECRET)?.trim();
  if (!secret || !deps.signBackendToken) {
    return errorResponse(
      'BACKEND_AUTH_UNAVAILABLE',
      'Newspaper backend session bridge is not configured.',
      401
    );
  }

  const username = (officer.username || '').trim();
  const rawRole = (officer.role || '').trim();
  const mappedRole = STRICT_ROLE_MAP[rawRole];
  if (!username || !mappedRole) {
    // Reject `director_konkan` and any unapproved role rather than escalating to admin.
    return errorResponse(
      'FORBIDDEN',
      'Your role is not authorized for Newspaper API access.',
      403
    );
  }

  let districtCode: string | null = null;
  if (mappedRole === 'District Collector' || mappedRole === 'DIO Desk') {
    districtCode = resolveStrictDistrictCode(officer.district, deps.lookupDistrictCode);
    if (!districtCode) {
      return errorResponse(
        'FORBIDDEN',
        'A valid canonical district assignment is required for Newspaper API access.',
        403
      );
    }
  }

  const signed = await deps.signBackendToken({
    sub: username,
    role: mappedRole,
    district_code: districtCode,
  });
  return { token: signed, authViaCookie };
}

function createByteLimitStream(
  source: ReadableStream<Uint8Array>,
  maxBytes: number
): ReadableStream<Uint8Array> {
  let seen = 0;
  const limiter = new TransformStream<Uint8Array, Uint8Array>({
    transform(chunk, controller) {
      seen += chunk.byteLength;
      if (seen > maxBytes) {
        controller.error(new BodyLimitExceededError());
        return;
      }
      controller.enqueue(chunk);
    },
  });
  return source.pipeThrough(limiter);
}

function combineSignals(
  callerSignal: AbortSignal,
  timeoutMs: number
): { signal: AbortSignal; cleanup: () => void; didTimeout: () => boolean } {
  const controller = new AbortController();
  let timedOut = false;

  const onAbort = () => controller.abort(callerSignal.reason);
  if (callerSignal.aborted) {
    controller.abort(callerSignal.reason);
  } else {
    callerSignal.addEventListener('abort', onAbort, { once: true });
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort(new Error('Upstream timeout'));
  }, timeoutMs);

  const cleanup = () => {
    clearTimeout(timer);
    callerSignal.removeEventListener('abort', onAbort);
  };

  return { signal: controller.signal, cleanup, didTimeout: () => timedOut };
}

function sanitizeErrorMessage(raw: string, upstreamOrigin: string): string {
  let msg = raw.trim() || 'Upstream request failed.';
  if (upstreamOrigin) {
    msg = msg.split(upstreamOrigin).join('[backend]');
  }
  msg = msg.replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [redacted]');
  if (msg.length > 400) {
    msg = `${msg.slice(0, 397)}...`;
  }
  return msg;
}

async function normalizeUpstreamErrorResponse(
  upstream: Response,
  upstreamOrigin: string
): Promise<Response> {
  let errorCode = `UPSTREAM_${upstream.status}`;
  let message =
    upstream.status === 401
      ? 'Authentication failed.'
      : upstream.status === 403
        ? 'Access forbidden.'
        : upstream.status === 404
          ? 'Requested resource was not found.'
          : upstream.status === 413
            ? 'Uploaded file exceeds maximum allowed size.'
            : 'Newspaper backend request failed.';

  const contentType = (upstream.headers.get('content-type') || '').toLowerCase();
  if (contentType.includes('application/json')) {
    try {
      const payload: unknown = await upstream.json();
      if (typeof payload === 'object' && payload !== null) {
        const obj = payload as Record<string, unknown>;
        if (typeof obj.error_code === 'string' && typeof obj.message === 'string') {
          errorCode = obj.error_code;
          message = sanitizeErrorMessage(obj.message, upstreamOrigin);
        } else if (typeof obj.detail === 'string') {
          errorCode =
            upstream.status === 401
              ? 'UNAUTHORIZED'
              : upstream.status === 403
                ? 'FORBIDDEN'
                : upstream.status === 422
                  ? 'VALIDATION_ERROR'
                  : errorCode;
          message = sanitizeErrorMessage(obj.detail, upstreamOrigin);
        } else if (Array.isArray(obj.detail)) {
          errorCode = 'VALIDATION_ERROR';
          message = 'Request validation failed.';
        }
      }
    } catch {
      // Keep sanitized default message if upstream JSON is malformed.
    }
  }

  return errorResponse(errorCode, message, upstream.status);
}

function buildSafeImageResponse(upstream: Response): Response {
  const headers = new Headers();
  for (const name of SAFE_IMAGE_RESPONSE_HEADERS) {
    const val = upstream.headers.get(name);
    if (val !== null && val !== '') {
      headers.set(name, val);
    }
  }

  // Never allow protected newspaper assets into shared public caches.
  headers.set('Cache-Control', 'private, no-store');
  headers.set('X-Content-Type-Options', 'nosniff');

  // Preserve Content-Length only when upstream body is untransformed.
  const encoding = (upstream.headers.get('content-encoding') || '').trim().toLowerCase();
  if (!encoding || encoding === 'identity') {
    const contentLength = upstream.headers.get('content-length');
    if (contentLength && /^\d+$/.test(contentLength.trim())) {
      headers.set('Content-Length', contentLength.trim());
    }
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers,
  });
}

function buildSafeJsonResponse(upstream: Response): Response {
  const headers = new Headers({
    'Content-Type': upstream.headers.get('content-type') || 'application/json; charset=utf-8',
    'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  return new Response(upstream.body, {
    status: upstream.status,
    headers,
  });
}

export function createNewspaperProxyHandlers(deps: NewspaperProxyDeps) {
  const fetchFn = deps.fetchImpl ?? globalThis.fetch;
  const maxMultipartBytes = deps.maxMultipartBytes ?? NEWSPAPER_MAX_MULTIPART_BYTES;
  const readTimeoutMs = deps.readTimeoutMs ?? NEWSPAPER_DEFAULT_TIMEOUT_MS;
  const uploadTimeoutMs = deps.uploadTimeoutMs ?? NEWSPAPER_UPLOAD_TIMEOUT_MS;

  async function handle(
    request: ProxyRequestLike,
    context: ProxyRouteContextLike
  ): Promise<Response> {
    const enabled = deps.isEnabled ? deps.isEnabled() : isNewspaperServerEnabled();
    if (!enabled) {
      return errorResponse(
        'FEATURE_DISABLED',
        'Newspaper frontend integration is disabled.',
        503
      );
    }

    const resolvedParams = await Promise.resolve(context.params);
    const segments = Array.isArray(resolvedParams?.path) ? resolvedParams.path : [];
    const matched = matchNewspaperRoute(segments);
    if (!matched) {
      return errorResponse('NOT_FOUND', 'Newspaper API route not found.', 404);
    }

    const method = request.method.toUpperCase();
    if (!matched.allowedMethods.includes(method)) {
      return errorResponse(
        'METHOD_NOT_ALLOWED',
        `HTTP method ${method} is not allowed on this Newspaper endpoint.`,
        405,
        { Allow: matched.allowedMethods.join(', ') }
      );
    }

    // Parse incoming query string strictly: reject token-like params and filter to allowlist.
    let incomingUrl: URL;
    try {
      incomingUrl = new URL(request.url, 'http://localhost');
    } catch {
      return errorResponse('VALIDATION_ERROR', 'Malformed request URL.', 400);
    }

    const filteredParams = new URLSearchParams();
    for (const [key, value] of incomingUrl.searchParams.entries()) {
      const lower = key.toLowerCase();
      if (FORBIDDEN_QUERY_PARAM_NAMES.has(lower)) {
        return errorResponse(
          'TOKEN_IN_QUERY_FORBIDDEN',
          'Authentication tokens must not be passed in URL query parameters.',
          400
        );
      }
      if (lower === 'include_mock') {
        return errorResponse(
          'FORBIDDEN',
          'include_mock is not permitted on user-facing Newspaper routes.',
          403
        );
      }
      if (matched.allowedQueryParams.has(key)) {
        filteredParams.append(key, value);
      }
    }

    // Authenticate caller strictly before touching upstream or reading upload payloads.
    const authResult = await resolveUpstreamBearerToken(request, deps);
    if (authResult instanceof Response) {
      return authResult;
    }

    if (method === 'POST' && authResult.authViaCookie && !verifySameOriginForCookiePost(request)) {
      return errorResponse(
        'CSRF_ORIGIN_MISMATCH',
        'Cross-origin state-changing Newspaper requests are forbidden.',
        403
      );
    }

    // Construct target URL strictly from trusted server config and canonical matched path.
    const targetUrl = deps.resolveBackendEndpoint(matched.upstreamPath);
    if (targetUrl.pathname !== matched.upstreamPath) {
      return errorResponse('INTERNAL_ERROR', 'Invalid upstream Newspaper path resolution.', 500);
    }
    targetUrl.search = filteredParams.toString();
    const upstreamOrigin = targetUrl.origin;

    const upstreamHeaders = new Headers({
      Authorization: `Bearer ${authResult.token}`,
      Accept: matched.kind === 'page_image' ? 'image/*' : 'application/json',
      'Accept-Encoding': 'identity',
    });

    let upstreamBody: BodyInit | undefined;
    let duplex: 'half' | undefined;
    let effectiveTimeoutMs = readTimeoutMs;

    if (matched.kind === 'edition_upload') {
      effectiveTimeoutMs = uploadTimeoutMs;
      const contentType = request.headers.get('content-type') || '';
      if (!/^multipart\/form-data\s*;\s*.*boundary=/i.test(contentType)) {
        return errorResponse(
          'VALIDATION_ERROR',
          'Upload requires multipart/form-data with boundary.',
          400
        );
      }

      const contentLengthHeader = request.headers.get('content-length');
      if (contentLengthHeader) {
        const declared = Number.parseInt(contentLengthHeader.trim(), 10);
        if (!Number.isFinite(declared) || declared < 0) {
          return errorResponse('VALIDATION_ERROR', 'Invalid Content-Length header.', 400);
        }
        if (declared > maxMultipartBytes) {
          return errorResponse(
            'PAYLOAD_TOO_LARGE',
            'Uploaded file exceeds maximum allowed size.',
            413
          );
        }
        upstreamHeaders.set('Content-Length', String(declared));
      }

      if (!request.body) {
        return errorResponse('VALIDATION_ERROR', 'Upload request body cannot be empty.', 400);
      }

      upstreamHeaders.set('Content-Type', contentType);
      upstreamBody = createByteLimitStream(request.body, maxMultipartBytes);
      duplex = 'half';
    }

    const { signal, cleanup, didTimeout } = combineSignals(request.signal, effectiveTimeoutMs);

    try {
      const fetchOptions: RequestInit & { duplex?: 'half' } = {
        method,
        headers: upstreamHeaders,
        body: upstreamBody,
        redirect: 'error',
        cache: 'no-store',
        signal,
      };
      if (duplex) {
        fetchOptions.duplex = duplex;
      }

      const upstream = await fetchFn(targetUrl.toString(), fetchOptions);

      if (!upstream.ok) {
        return await normalizeUpstreamErrorResponse(upstream, upstreamOrigin);
      }

      if (matched.kind === 'page_image') {
        const respType = (upstream.headers.get('content-type') || '').toLowerCase();
        if (!respType.startsWith('image/')) {
          return errorResponse(
            'INVALID_IMAGE_RESPONSE',
            'Upstream Newspaper image endpoint returned a non-image payload.',
            502
          );
        }
        return buildSafeImageResponse(upstream);
      }

      return buildSafeJsonResponse(upstream);
    } catch (err: unknown) {
      if (err instanceof BodyLimitExceededError || (err instanceof Error && err.cause instanceof BodyLimitExceededError)) {
        return errorResponse(
          'PAYLOAD_TOO_LARGE',
          'Uploaded file exceeds maximum allowed size.',
          413
        );
      }
      if (didTimeout()) {
        return errorResponse(
          'UPSTREAM_TIMEOUT',
          'Newspaper backend request timed out.',
          504
        );
      }
      if (request.signal.aborted) {
        return errorResponse('REQUEST_ABORTED', 'Client cancelled the request.', 499);
      }
      return errorResponse(
        'UPSTREAM_UNAVAILABLE',
        'Newspaper backend service is currently unavailable.',
        502
      );
    } finally {
      cleanup();
    }
  }

  const unsupportedMethod = async (
    request: ProxyRequestLike,
    context: ProxyRouteContextLike
  ): Promise<Response> => {
    const enabled = deps.isEnabled ? deps.isEnabled() : isNewspaperServerEnabled();
    if (!enabled) {
      return errorResponse(
        'FEATURE_DISABLED',
        'Newspaper frontend integration is disabled.',
        503
      );
    }
    const resolvedParams = await Promise.resolve(context.params);
    const segments = Array.isArray(resolvedParams?.path) ? resolvedParams.path : [];
    const matched = matchNewspaperRoute(segments);
    if (!matched) {
      return errorResponse('NOT_FOUND', 'Newspaper API route not found.', 404);
    }
    return errorResponse(
      'METHOD_NOT_ALLOWED',
      `HTTP method ${request.method.toUpperCase()} is not allowed on this Newspaper endpoint.`,
      405,
      { Allow: matched.allowedMethods.join(', ') }
    );
  };

  return {
    GET: handle,
    POST: handle,
    PUT: unsupportedMethod,
    PATCH: unsupportedMethod,
    DELETE: unsupportedMethod,
    HEAD: unsupportedMethod,
  };
}
