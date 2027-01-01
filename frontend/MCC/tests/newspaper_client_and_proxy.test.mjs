import { after, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

// Transpile the four TypeScript Newspaper modules in an isolated temp directory
// using the repository's existing `typescript` devDependency so the test executes
// real runtime code on both Node 20+ CI and Node 26 without altering tsconfig.json
// or duplicating `.js` source files.
const tmpModuleDir = fs.mkdtempSync(path.join(os.tmpdir(), 'eureka-np5a-test-'));
after(() => {
  fs.rmSync(tmpModuleDir, { recursive: true, force: true });
});

function loadNewspaperModule(fileName) {
  const srcPath = path.join(process.cwd(), 'src', 'lib', 'newspaper', fileName);
  const src = fs.readFileSync(srcPath, 'utf8');
  const transpiled = ts.transpileModule(src, {
    fileName,
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
    },
  });
  const rewritten = transpiled.outputText
    .replaceAll("from './config'", "from './config.mjs'")
    .replaceAll("from './types'", "from './types.mjs'");
  const outName = fileName.replace(/\.ts$/, '.mjs');
  const outPath = path.join(tmpModuleDir, outName);
  fs.writeFileSync(outPath, rewritten, 'utf8');
  return pathToFileURL(outPath).href;
}

const typesUrl = loadNewspaperModule('types.ts');
const configUrl = loadNewspaperModule('config.ts');
const clientUrl = loadNewspaperModule('client.ts');
const proxyUrl = loadNewspaperModule('proxy.ts');

const {
  NEWSPAPER_MAX_UPLOAD_BYTES,
  isNewspaperClientEnabled,
  isNewspaperDevAuthBridgeAllowed,
  isNewspaperServerEnabled,
  isValidIsoDate,
  isValidUuid,
} = await import(configUrl);
const {
  getEditionDetails,
  getOperations,
  getPageImage,
  getPageImageUrl,
  getPageMetadata,
  getPageText,
  getProcessingStatus,
  listEditionPages,
  listEditions,
  listPublications,
  retryFailedPage,
  searchContent,
  uploadEdition,
} = await import(clientUrl);
const {
  createNewspaperProxyHandlers,
  matchNewspaperRoute,
} = await import(proxyUrl);
const { CANONICAL_PUBLICATION_CODES, NewspaperClientError } = await import(typesUrl);

const EDITION_ID = '11111111-2222-4333-8444-555555555555';
const PAGE_ID = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
const OTHER_EDITION_ID = '99999999-8888-4777-8666-555555555555';

// Minimal valid 1x1 PNG binary fixture (synthesized in memory, no private assets).
const SAMPLE_PNG_BYTES = Buffer.from(
  '89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082',
  'hex'
);
const SAMPLE_PNG_SHA256 = crypto.createHash('sha256').update(SAMPLE_PNG_BYTES).digest('hex');

function makeProxy(overrides = {}) {
  const calls = [];
  const defaultFetch = async (url, init) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify([]), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };
  const handlers = createNewspaperProxyHandlers({
    resolveBackendEndpoint: (upstreamPath) => {
      const clean = upstreamPath.startsWith('/') ? upstreamPath.slice(1) : upstreamPath;
      return new URL(clean, 'http://127.0.0.1:8000/');
    },
    verifyFrontendToken: async (token) => {
      if (token === 'fe-admin-token') {
        return {
          valid: true,
          user: { username: 'admin', role: 'dg_admin', district: 'All', division: 'All Maharashtra' },
        };
      }
      if (token === 'fe-collector-palghar') {
        return {
          valid: true,
          user: { username: 'col_palghar', role: 'collector', district: 'Palghar', division: 'Konkan' },
        };
      }
      if (token === 'fe-collector-ambiguous-mumbai') {
        return {
          valid: true,
          user: { username: 'col_mumbai', role: 'collector', district: 'Mumbai', division: 'Konkan' },
        };
      }
      if (token === 'fe-director-konkan') {
        return {
          valid: true,
          user: { username: 'dir_konkan', role: 'director_konkan', district: 'All', division: 'Konkan' },
        };
      }
      return { valid: false };
    },
    lookupDistrictCode: (name) => {
      const map = { palghar: 'MH-03', 'mumbai city': 'MH-01', 'mumbai suburban': 'MH-02', pune: 'MH-07' };
      return map[name.toLowerCase().trim()] ?? null;
    },
    getFastApiJwtSecret: () => 'unit-test-bridge-secret',
    isDevAuthBridgeAllowed: () => true,
    signBackendToken: async (claims) => `bridged:${claims.sub}:${claims.role}:${claims.district_code ?? 'ALL'}`,
    isEnabled: () => true,
    fetchImpl: defaultFetch,
    ...overrides,
  });
  return { handlers, calls };
}

function makeRequest(url, options = {}) {
  const {
    method = 'GET',
    headers = {},
    body = null,
    cookies = {},
    signal = new AbortController().signal,
  } = options;
  return {
    method,
    url,
    headers: new Headers(headers),
    body,
    signal,
    cookies: {
      get: (name) => (name in cookies ? { value: cookies[name] } : undefined),
    },
  };
}

function makeCtx(path) {
  return { params: Promise.resolve({ path }) };
}

describe('Phase 5A L1 — Config, Feature Flags & Canonical Constants', () => {
  it('defaults both server and client Newspaper feature flags to disabled', () => {
    assert.equal(isNewspaperServerEnabled({}), false);
    assert.equal(isNewspaperServerEnabled({ NEWSPAPER_INTEGRATION_ENABLED: 'false' }), false);
    assert.equal(isNewspaperServerEnabled({ NEWSPAPER_INTEGRATION_ENABLED: '1' }), false);
    assert.equal(isNewspaperServerEnabled({ NEWSPAPER_INTEGRATION_ENABLED: 'true' }), true);

    assert.equal(isNewspaperClientEnabled(''), false);
    assert.equal(isNewspaperClientEnabled('false'), false);
    assert.equal(isNewspaperClientEnabled('true'), true);
  });

  it('validates UUIDs, ISO calendar dates, and canonical publication slugs', () => {
    assert.equal(isValidUuid(EDITION_ID), true);
    assert.equal(isValidUuid('not-a-uuid'), false);
    assert.equal(isValidIsoDate('2026-12-13'), true);
    assert.equal(isValidIsoDate('2026-02-30'), false);
    assert.equal(isValidIsoDate('13-12-2026'), false);
    assert.deepEqual(CANONICAL_PUBLICATION_CODES, [
      'lokmat',
      'loksatta',
      'maharashtratimes',
      'sakal',
      'lokmat_samachar',
    ]);
    assert.equal(NEWSPAPER_MAX_UPLOAD_BYTES, 100 * 1024 * 1024);
  });
});

describe('Phase 5A L1 — Proxy Route Allowlist & Path Traversal Defenses', () => {
  it('reads management capabilities through the GET-only operations route', async () => {
    const route = matchNewspaperRoute(['operations']);
    assert.deepEqual(route.allowedMethods, ['GET']);
    assert.equal(route.upstreamPath, '/api/v1/newspaper/operations');
    assert.equal(route.allowedQueryParams.size, 0);
    assert.equal(matchNewspaperRoute(['operations', 'secrets']), null);
    const result = await getOperations({ fetchImpl: async (url, init) => {
      assert.equal(String(url), '/api/newspaper/operations');
      assert.equal(init.method, 'GET');
      return Response.json({ can_manage: false });
    } });
    assert.deepEqual(result, { can_manage: false });
  });

  it('matches all 11 Phase 4E routes and checks static upload before dynamic UUID', () => {
    assert.equal(matchNewspaperRoute(['publications'])?.kind, 'publications');
    assert.equal(matchNewspaperRoute(['editions'])?.kind, 'editions');
    assert.equal(matchNewspaperRoute(['editions', 'upload'])?.kind, 'edition_upload');
    assert.deepEqual(matchNewspaperRoute(['editions', 'upload'])?.allowedMethods, ['POST']);
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID])?.kind, 'edition_detail');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'status'])?.kind, 'edition_status');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'pages'])?.kind, 'edition_pages');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'pages', PAGE_ID])?.kind, 'page_metadata');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'pages', PAGE_ID, 'image'])?.kind, 'page_image');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'pages', PAGE_ID, 'text'])?.kind, 'page_text');
    assert.equal(matchNewspaperRoute(['search'])?.kind, 'search');
    assert.equal(matchNewspaperRoute(['editions', EDITION_ID, 'pages', PAGE_ID, 'retry'])?.kind, 'page_retry');
  });

  it('rejects arbitrary backend routes, traversal segments, encoded slashes, and invalid IDs', () => {
    const blocked = [
      [],
      ['..', 'auth', 'token'],
      ['editions', '..'],
      ['editions', 'not-a-uuid'],
      ['editions', EDITION_ID, 'pages', 'bad-id', 'image'],
      ['editions', 'upload', 'extra'],
      ['publications%2f..%2fhealth'],
      ['editions', 'foo\\bar'],
      ['auth', 'token'],
      ['copilot', 'query'],
      ['editions', EDITION_ID, 'evidence'],
    ];
    for (const segs of blocked) {
      assert.equal(matchNewspaperRoute(segs), null, `Expected rejection for ${JSON.stringify(segs)}`);
    }
  });
});

describe('Phase 5A L2 — Proxy Auth, CSRF, Header Filtering, Streaming & Error Handling (Mocked Upstream)', () => {
  it('fails closed with 503 when server feature flag is disabled', async () => {
    const { handlers, calls } = makeProxy({ isEnabled: () => false });
    const res = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(res.status, 503);
    const json = await res.json();
    assert.equal(json.error_code, 'FEATURE_DISABLED');
    assert.equal(calls.length, 0);
  });

  it('rejects unauthenticated requests and unsigned maha_auth_user cookie (no admin default)', async () => {
    const { handlers, calls } = makeProxy();
    const res1 = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications'),
      makeCtx(['publications'])
    );
    assert.equal(res1.status, 401);

    const res2 = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_user: JSON.stringify({ username: 'admin', role: 'dg_admin' }) },
      }),
      makeCtx(['publications'])
    );
    assert.equal(res2.status, 401);
    assert.equal(calls.length, 0);
  });

  it('rejects unsupported routes (404), wrong methods (405 + Allow), query tokens (400), and include_mock (403)', async () => {
    const { handlers, calls } = makeProxy();
    const authHeaders = { Authorization: 'Bearer fe-admin-token' };

    const r404 = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/health', { headers: authHeaders }),
      makeCtx(['health'])
    );
    assert.equal(r404.status, 404);

    const r405Get = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/editions/upload', { headers: authHeaders }),
      makeCtx(['editions', 'upload'])
    );
    assert.equal(r405Get.status, 405);
    assert.equal(r405Get.headers.get('allow'), 'POST');

    const r405Put = await handlers.PUT(
      makeRequest('http://localhost:3000/api/newspaper/publications', { method: 'PUT', headers: authHeaders }),
      makeCtx(['publications'])
    );
    assert.equal(r405Put.status, 405);
    assert.equal(r405Put.headers.get('allow'), 'GET');

    const rTokenQuery = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications?token=secret', { headers: authHeaders }),
      makeCtx(['publications'])
    );
    assert.equal(rTokenQuery.status, 400);
    assert.equal((await rTokenQuery.json()).error_code, 'TOKEN_IN_QUERY_FORBIDDEN');

    const rMock = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/search?q=test&include_mock=true', { headers: authHeaders }),
      makeCtx(['search'])
    );
    assert.equal(rMock.status, 403);
    assert.equal(calls.length, 0);
  });

  it('enforces strict role/district bridging and fails closed when FASTAPI_JWT_SECRET is unset', async () => {
    const { handlers: noSecretHandlers } = makeProxy({ getFastApiJwtSecret: () => undefined });
    const rNoSecret = await noSecretHandlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rNoSecret.status, 401);
    assert.equal((await rNoSecret.json()).error_code, 'BACKEND_AUTH_UNAVAILABLE');

    const { handlers } = makeProxy();
    const rDir = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'fe-director-konkan' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rDir.status, 403);

    const rAmbig = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'fe-collector-ambiguous-mumbai' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rAmbig.status, 403);

    const rPalghar = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/editions', {
        cookies: { maha_auth_token: 'fe-collector-palghar' },
      }),
      makeCtx(['editions'])
    );
    assert.equal(rPalghar.status, 200);
  });

  it('forwards maha_backend_token cookie directly and enforces same-origin CSRF check on cookie POST', async () => {
    const { handlers, calls } = makeProxy();

    const rCrossOrigin = await handlers.POST(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/retry`, {
        method: 'POST',
        headers: { Host: 'localhost:3000', Origin: 'https://evil.example' },
        cookies: { maha_backend_token: 'backend-jwt-value' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'retry'])
    );
    assert.equal(rCrossOrigin.status, 403);
    assert.equal((await rCrossOrigin.json()).error_code, 'CSRF_ORIGIN_MISMATCH');
    assert.equal(calls.length, 0);

    const rSameOrigin = await handlers.POST(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/retry`, {
        method: 'POST',
        headers: { Host: 'localhost:3000', Origin: 'http://localhost:3000' },
        cookies: { maha_backend_token: 'backend-jwt-value' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'retry'])
    );
    assert.equal(rSameOrigin.status, 200);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].init.redirect, 'error');
    const sentHeaders = new Headers(calls[0].init.headers);
    assert.equal(sentHeaders.get('authorization'), 'Bearer backend-jwt-value');
    assert.equal(sentHeaders.get('cookie'), null);
  });

  it('streams binary PNG image bytes unchanged, preserves safe headers, and enforces private no-store', async () => {
    const { handlers, calls } = makeProxy({
      fetchImpl: async (url, init) => {
        calls.push({ url: String(url), init });
        return new Response(SAMPLE_PNG_BYTES, {
          status: 200,
          headers: {
            'Content-Type': 'image/png',
            'Content-Length': String(SAMPLE_PNG_BYTES.byteLength),
            'Cache-Control': 'public, max-age=86400',
            ETag: `"${SAMPLE_PNG_SHA256}"`,
            'X-Content-Type-Options': 'nosniff',
            'X-Physical-Page-Number': '10',
            'X-Image-Width-Px': '1',
            'X-Image-Height-Px': '1',
            'Set-Cookie': 'internal=should-drop',
            'X-Internal-Storage-Key': 'pages/private/secret.png',
          },
        });
      },
    });

    const res = await handlers.GET(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/image`, {
        headers: { Authorization: 'Bearer fe-admin-token', 'X-Role': 'spoofed' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'image'])
    );

    assert.equal(res.status, 200);
    assert.equal(res.headers.get('content-type'), 'image/png');
    assert.equal(res.headers.get('content-length'), String(SAMPLE_PNG_BYTES.byteLength));
    assert.equal(res.headers.get('cache-control'), 'private, no-store');
    assert.equal(res.headers.get('etag'), `"${SAMPLE_PNG_SHA256}"`);
    assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
    assert.equal(res.headers.get('x-physical-page-number'), '10');
    assert.equal(res.headers.get('x-image-width-px'), '1');
    assert.equal(res.headers.get('x-image-height-px'), '1');
    assert.equal(res.headers.get('set-cookie'), null);
    assert.equal(res.headers.get('x-internal-storage-key'), null);

    const outBuf = Buffer.from(await res.arrayBuffer());
    assert.equal(crypto.createHash('sha256').update(outBuf).digest('hex'), SAMPLE_PNG_SHA256);
    assert.equal(new Headers(calls[0].init.headers).get('x-role'), null);
  });

  it('rejects non-image upstream response on image endpoint with 502', async () => {
    const { handlers } = makeProxy({
      fetchImpl: async () =>
        new Response(JSON.stringify({ unexpected: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    });
    const res = await handlers.GET(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/image`, {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'image'])
    );
    assert.equal(res.status, 502);
    assert.equal((await res.json()).error_code, 'INVALID_IMAGE_RESPONSE');
  });

  it('preserves Marathi Unicode query params, fuzzy=false, and drops unknown query params', async () => {
    const { handlers, calls } = makeProxy();
    const res = await handlers.GET(
      makeRequest(
        `http://localhost:3000/api/newspaper/search?q=${encodeURIComponent('महाराष्ट्र शासन')}&fuzzy=false&extra=ignored`,
        { headers: { Authorization: 'Bearer fe-admin-token' } }
      ),
      makeCtx(['search'])
    );
    assert.equal(res.status, 200);
    const sent = new URL(calls[0].url);
    assert.equal(sent.pathname, '/api/v1/newspaper/search');
    assert.equal(sent.searchParams.get('q'), 'महाराष्ट्र शासन');
    assert.equal(sent.searchParams.get('fuzzy'), 'false');
    assert.equal(sent.searchParams.has('extra'), false);
  });

  it('streams multipart uploads with boundary preservation and enforces byte limit (413)', async () => {
    const { handlers, calls } = makeProxy({
      maxMultipartBytes: 512,
      fetchImpl: async (url, init) => {
        const reader = init.body.getReader();
        const chunks = [];
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          chunks.push(Buffer.from(value));
        }
        calls.push({ url: String(url), contentType: new Headers(init.headers).get('content-type'), bytes: Buffer.concat(chunks) });
        return new Response(
          JSON.stringify({
            edition_id: EDITION_ID,
            publication_code: 'lokmat',
            edition_code: 'mumbai-city',
            publish_date: '2026-12-13',
            status: 'QUEUED',
            original_sha256: SAMPLE_PNG_SHA256,
            page_count: 1,
            jobs_enqueued: 1,
            created: true,
            deduplicated: false,
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } }
        );
      },
    });

    const smallBody = new Blob(['--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n--b--\r\n']);
    const rOk = await handlers.POST(
      makeRequest('http://localhost:3000/api/newspaper/editions/upload', {
        method: 'POST',
        headers: {
          Authorization: 'Bearer fe-admin-token',
          'Content-Type': 'multipart/form-data; boundary=b',
        },
        body: smallBody.stream(),
      }),
      makeCtx(['editions', 'upload'])
    );
    assert.equal(rOk.status, 202);
    assert.equal(calls[0].contentType, 'multipart/form-data; boundary=b');

    // Missing Content-Length oversized stream must still be cut off with 413.
    const bigBody = new Blob([Buffer.alloc(1024, 0x41)]);
    const rBig = await handlers.POST(
      makeRequest('http://localhost:3000/api/newspaper/editions/upload', {
        method: 'POST',
        headers: {
          Authorization: 'Bearer fe-admin-token',
          'Content-Type': 'multipart/form-data; boundary=b',
        },
        body: bigBody.stream(),
      }),
      makeCtx(['editions', 'upload'])
    );
    assert.equal(rBig.status, 413);
    assert.equal((await rBig.json()).error_code, 'PAYLOAD_TOO_LARGE');

    // Declared Content-Length over limit rejected early.
    const rDeclaredBig = await handlers.POST(
      makeRequest('http://localhost:3000/api/newspaper/editions/upload', {
        method: 'POST',
        headers: {
          Authorization: 'Bearer fe-admin-token',
          'Content-Type': 'multipart/form-data; boundary=b',
          'Content-Length': '9999',
        },
        body: smallBody.stream(),
      }),
      makeCtx(['editions', 'upload'])
    );
    assert.equal(rDeclaredBig.status, 413);
  });

  it('sanitizes backend URLs/tokens in upstream errors and maps outage/timeout to 502/504', async () => {
    const { handlers: errHandlers } = makeProxy({
      fetchImpl: async () =>
        new Response(
          JSON.stringify({
            detail: 'Failed calling http://127.0.0.1:8000/secret with Bearer abc.def.ghi',
          }),
          { status: 500, headers: { 'Content-Type': 'application/json' } }
        ),
    });
    const rErr = await errHandlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rErr.status, 500);
    const errJson = await rErr.json();
    assert.ok(!errJson.message.includes('127.0.0.1:8000'));
    assert.ok(!errJson.message.includes('abc.def.ghi'));

    const { handlers: downHandlers } = makeProxy({
      fetchImpl: async () => {
        throw new Error('connect ECONNREFUSED');
      },
    });
    const rDown = await downHandlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rDown.status, 502);

    const { handlers: timeoutHandlers } = makeProxy({
      readTimeoutMs: 25,
      fetchImpl: async (_url, init) =>
        new Promise((_resolve, reject) => {
          init.signal.addEventListener('abort', () => reject(new Error('aborted')));
        }),
    });
    const rTimeout = await timeoutHandlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rTimeout.status, 504);
    assert.equal((await rTimeout.json()).error_code, 'UPSTREAM_TIMEOUT');
  });
});

describe('Phase 5A L1 — Typed Newspaper API Client (Mocked Fetch)', () => {
  it('exercises all 11 operations with exact URLs, Marathi encoding, explicit false, and zero token URLs', async () => {
    const requests = [];
    const mockFetch = async (url, init) => {
      requests.push({ url: String(url), method: init.method, init });
      if (String(url).endsWith('/image')) {
        return new Response(SAMPLE_PNG_BYTES, {
          status: 200,
          headers: {
            'Content-Type': 'image/png',
            'Content-Length': String(SAMPLE_PNG_BYTES.byteLength),
            'Cache-Control': 'private, no-store',
            ETag: `"${SAMPLE_PNG_SHA256}"`,
            'X-Content-Type-Options': 'nosniff',
            'X-Physical-Page-Number': '10',
            'X-Image-Width-Px': '1',
            'X-Image-Height-Px': '1',
          },
        });
      }
      if (String(url).endsWith('/editions/upload')) {
        assert.equal(init?.body.get('process_after'), '2026-12-13T12:00:00.000Z');
        return new Response(
          JSON.stringify({
            edition_id: EDITION_ID,
            publication_code: 'lokmat',
            edition_code: 'mumbai-city',
            publish_date: '2026-12-13',
            status: 'QUEUED',
            original_sha256: SAMPLE_PNG_SHA256,
            page_count: 12,
            jobs_enqueued: 12,
            created: true,
            deduplicated: false,
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } }
        );
      }
      if (String(url).endsWith('/retry')) {
        return new Response(
          JSON.stringify({
            edition_id: EDITION_ID,
            page_id: PAGE_ID,
            physical_page_number: 10,
            page_status: 'RETRY_ELIGIBLE',
            edition_status: 'PROCESSING',
            requeued: true,
          }),
          { status: 202, headers: { 'Content-Type': 'application/json' } }
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };
    const opts = { fetchImpl: mockFetch };

    await listPublications(opts);
    await listEditions({ publication_code: 'lokmat', publish_date: '2026-12-13', limit: 10, offset: 0 }, opts);
    await getEditionDetails(EDITION_ID, opts);
    await getProcessingStatus(EDITION_ID, opts);
    await listEditionPages(EDITION_ID, { limit: 25, offset: 0 }, opts);
    await getPageMetadata(EDITION_ID, PAGE_ID, opts);
    const imgUrl = getPageImageUrl(EDITION_ID, PAGE_ID);
    assert.equal(imgUrl, `/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/image`);
    const img = await getPageImage(EDITION_ID, PAGE_ID, opts);
    assert.equal(img.sha256, SAMPLE_PNG_SHA256);
    assert.equal(img.imageWidthPx, 1);
    assert.equal(img.imageHeightPx, 1);
    assert.equal(img.physicalPageNumber, 10);
    await getPageText(EDITION_ID, PAGE_ID, opts);
    await searchContent({ q: 'लोकमत मुंबई', fuzzy: false, edition_id: EDITION_ID, limit: 15, offset: 0 }, opts);
    const upload = await uploadEdition(
      {
        publication_code: 'lokmat',
        publication_name: 'Lokmat',
        edition_code: 'mumbai-city',
        publish_date: '2026-12-13',
        filename: 'lokmat.pdf',
        process_after: '2026-12-13T12:00:00.000Z',
        file: new Blob(['%PDF-1.4\n%%EOF'], { type: 'application/pdf' }),
      },
      opts
    );
    assert.equal(upload.httpStatus, 202);
    await retryFailedPage(EDITION_ID, PAGE_ID, opts);

    assert.equal(requests.length, 11);
    const searchUrl = new URL(requests[8].url, 'http://localhost');
    assert.equal(searchUrl.searchParams.get('q'), 'लोकमत मुंबई');
    assert.equal(searchUrl.searchParams.get('fuzzy'), 'false');
    assert.equal(searchUrl.searchParams.get('edition_id'), EDITION_ID);
    assert.equal(searchUrl.searchParams.has('date_from'), false);
    assert.equal(searchUrl.searchParams.has('date_to'), false);
    assert.equal(requests[9].method, 'POST');
    assert.ok(requests[9].init.body instanceof FormData);
    assert.equal(requests[9].init.body.get('publication_code'), 'lokmat');
    assert.equal(requests[9].init.body.get('publish_date'), '2026-12-13');
    assert.equal(new Headers(requests[9].init.headers).get('content-type'), null);
    assert.equal(requests[10].method, 'POST');
    for (const r of requests) {
      assert.ok(!r.url.includes('token='), `Token leaked in URL: ${r.url}`);
    }
  });

  it('rejects invalid identifiers and surfaces structured errors without mock fallback or mutation retry', async () => {
    await assert.rejects(
      () => getEditionDetails('bad-id'),
      (err) => err instanceof NewspaperClientError && err.errorCode === 'INVALID_IDENTIFIER'
    );
    await assert.rejects(
      () => listEditions({ date_from: '2026-99-99' }),
      (err) => err instanceof NewspaperClientError && err.errorCode === 'VALIDATION_ERROR'
    );

    let retryAttempts = 0;
    await assert.rejects(
      () =>
        retryFailedPage(OTHER_EDITION_ID, PAGE_ID, {
          fetchImpl: async () => {
            retryAttempts += 1;
            throw new Error('network down');
          },
        }),
      (err) => err instanceof NewspaperClientError && err.isRetryable === false && err.errorCode === 'NETWORK_ERROR'
    );
    assert.equal(retryAttempts, 1);

    const ac = new AbortController();
    ac.abort();
    await assert.rejects(
      () =>
        listPublications({
          signal: ac.signal,
          fetchImpl: async (_url, init) =>
            new Promise((_resolve, reject) => {
              if (init.signal.aborted) {
                const e = new Error('aborted');
                e.name = 'AbortError';
                reject(e);
              }
            }),
        }),
      (err) => err instanceof NewspaperClientError && err.isAborted === true
    );
  });

  it('enforces Phase 5B.1 auth bridge isolation Matrix A-L (no implicit prod bridging)', async () => {
    // Helper checks across env states
    assert.equal(isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'production' }), false); // A
    assert.equal(
      isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'production', NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED: 'true' }),
      false
    ); // B
    assert.equal(isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'development' }), false); // C
    assert.equal(
      isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'development', NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED: 'false' }),
      false
    ); // C
    assert.equal(
      isNewspaperDevAuthBridgeAllowed({ NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED: 'true' }),
      false
    ); // Unknown NODE_ENV
    assert.equal(
      isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'staging', NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED: 'true' }),
      false
    ); // Non-dev NODE_ENV
    assert.equal(
      isNewspaperDevAuthBridgeAllowed({ NODE_ENV: 'development', NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED: 'true' }),
      true
    ); // E

    // A/B/C: Signing secret alone (or bridge=false / prod) MUST fail closed with 401
    const { handlers: bridgeOff, calls: offCalls } = makeProxy({
      isDevAuthBridgeAllowed: () => false,
      getFastApiJwtSecret: () => 'configured-secret-should-not-activate-bridge',
    });
    const rOff = await bridgeOff.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rOff.status, 401);
    assert.equal((await rOff.json()).error_code, 'BACKEND_AUTH_UNAVAILABLE');
    assert.equal(offCalls.length, 0);

    // D: Dev bridge enabled + missing secret -> fail closed 401
    const { handlers: noSecret } = makeProxy({
      isDevAuthBridgeAllowed: () => true,
      getFastApiJwtSecret: () => '',
    });
    const rNoSec = await noSecret.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'fe-admin-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rNoSec.status, 401);
    assert.equal((await rNoSec.json()).error_code, 'BACKEND_AUTH_UNAVAILABLE');

    // F: Existing backend token cookie stays supported even when dev bridge is OFF
    const rBackendCookie = await bridgeOff.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_backend_token: 'real-backend-jwt' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rBackendCookie.status, 200);
    assert.equal(new Headers(offCalls[0].init.headers).get('authorization'), 'Bearer real-backend-jwt');

    // G: Invalid frontend cookie -> 401 UNAUTHORIZED
    const rBadFe = await bridgeOff.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        cookies: { maha_auth_token: 'invalid-expired-token' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rBadFe.status, 401);
    assert.equal((await rBadFe.json()).error_code, 'UNAUTHORIZED');

    // K: Invalid Authorization Bearer header forwarded verbatim with zero admin fallback (upstream rejects 401)
    const { handlers: kHandlers, calls: kCalls } = makeProxy({
      isDevAuthBridgeAllowed: () => false,
      fetchImpl: async (url, init) => {
        kCalls.push({ url: String(url), auth: new Headers(init.headers).get('authorization') });
        return new Response(JSON.stringify({ detail: 'Invalid token' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      },
    });
    const rBadBearer = await kHandlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/publications', {
        headers: { Authorization: 'Bearer not-a-valid-jwt' },
      }),
      makeCtx(['publications'])
    );
    assert.equal(rBadBearer.status, 401);
    assert.equal(kCalls[0].auth, 'Bearer not-a-valid-jwt');
  });

  it('preserves route.ts wiring safeguards and propagates 409/422/503/OCR-unavailable states cleanly', async () => {
    const routeSrc = fs.readFileSync(
      path.join(process.cwd(), 'src', 'app', 'api', 'newspaper', '[...path]', 'route.ts'),
      'utf8'
    );
    assert.ok(routeSrc.includes('isNewspaperDevAuthBridgeAllowed'), 'route.ts must guard bridge via isNewspaperDevAuthBridgeAllowed');
    assert.ok(!routeSrc.includes('NEXT_PUBLIC_NEWSPAPER_DEV_AUTH_BRIDGE'), 'Bridge flag must never be NEXT_PUBLIC');
    assert.ok(routeSrc.includes('getBackendEndpoint'), 'route.ts must reuse getBackendEndpoint');
    assert.ok(routeSrc.includes('lookupDistrictMeta'), 'route.ts must reuse lookupDistrictMeta');
    assert.ok(routeSrc.includes('verifyAuthToken'), 'route.ts must reuse verifyAuthToken');
    assert.ok(routeSrc.includes('createNewspaperProxyHandlers'), 'route.ts must delegate to proxy.ts');
    assert.ok(!routeSrc.includes('maha_auth_user'), 'route.ts must never trust unsigned maha_auth_user');
    assert.ok(!routeSrc.includes('dgipr_maha_command_center_secret'), 'route.ts must never hardcode JWT secret');
    assert.ok(!routeSrc.includes('/api/v1/auth/token'), 'route.ts must never call dev token endpoint');

    const { handlers } = makeProxy({
      fetchImpl: async (url) => {
        const u = String(url);
        if (u.endsWith('/image')) {
          return new Response(SAMPLE_PNG_BYTES, {
            status: 200,
            headers: {
              'Content-Type': 'image/png',
              'Content-Length': String(SAMPLE_PNG_BYTES.byteLength),
              ETag: `"${SAMPLE_PNG_SHA256}"`,
            },
          });
        }
        if (u.endsWith('/text')) {
          return new Response(
            JSON.stringify({
              page_id: PAGE_ID,
              edition_id: EDITION_ID,
              publication_code: 'lokmat',
              edition_code: 'mumbai-city',
              publish_date: '2026-12-13',
              physical_page_number: 1,
              printed_page_number: null,
              status: 'FAILED',
              image_available: true,
              ocr_text_available: false,
              ocr_text: null,
              extraction_method: null,
              ocr_engine: null,
              ocr_model_version: null,
              is_mock: false,
              engine_confidence_score: null,
              accuracy_verified: false,
              error_summary: 'OCR engine failed',
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }
          );
        }
        if (u.includes('/search')) {
          return new Response(
            JSON.stringify({ error_code: 'SEARCH_TIMEOUT', message: 'Search timed out', http_status: 503 }),
            { status: 503, headers: { 'Content-Type': 'application/json' } }
          );
        }
        return new Response(
          JSON.stringify({ error_code: 'DUPLICATE_CONFLICT', message: 'Edition conflict', http_status: 409 }),
          { status: 409, headers: { 'Content-Type': 'application/json' } }
        );
      },
    });

    const imgRes = await handlers.GET(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/image`, {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'image'])
    );
    const txtRes = await handlers.GET(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/text`, {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'text'])
    );
    assert.equal(imgRes.status, 200);
    assert.equal(txtRes.status, 200);
    const txtJson = await txtRes.json();
    assert.equal(txtJson.image_available, true);
    assert.equal(txtJson.ocr_text_available, false);
    assert.equal(txtJson.ocr_text, null);

    const searchRes = await handlers.GET(
      makeRequest('http://localhost:3000/api/newspaper/search?q=test', {
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['search'])
    );
    assert.equal(searchRes.status, 503);
    assert.equal((await searchRes.json()).error_code, 'SEARCH_TIMEOUT');

    const conflictRes = await handlers.POST(
      makeRequest(`http://localhost:3000/api/newspaper/editions/${EDITION_ID}/pages/${PAGE_ID}/retry`, {
        method: 'POST',
        headers: { Authorization: 'Bearer fe-admin-token' },
      }),
      makeCtx(['editions', EDITION_ID, 'pages', PAGE_ID, 'retry'])
    );
    assert.equal(conflictRes.status, 409);
  });
});
