import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { ApiError, apiRequest, apiSafe, buildApiUrl } from '../src/api/client.ts';
import { getDistrictPointsLost, getSourceDetailById, getTickerItems } from '../src/api/endpoints.ts';

describe('Centralized API Client Suite (Mocked Fetch)', () => {
  it('builds URLs with base override and skips null/undefined/empty query params', () => {
    assert.equal(
      buildApiUrl('/api/districts', { role: 'dg_admin', division: '', page: 2, q: null }, ''),
      '/api/districts?role=dg_admin&page=2'
    );
    assert.equal(
      buildApiUrl('api/v1/ticker', undefined, 'http://127.0.0.1:8000/'),
      'http://127.0.0.1:8000/api/v1/ticker'
    );
  });

  it('ignores server-only BACKEND_URL so client proxy requests stay relative', () => {
    const prevBackend = process.env.BACKEND_URL;
    const prevPublic = process.env.NEXT_PUBLIC_API_BASE_URL;
    process.env.BACKEND_URL = 'http://127.0.0.1:8000';
    process.env.NEXT_PUBLIC_API_BASE_URL = '';
    try {
      assert.equal(buildApiUrl('/api/v1/ticker'), '/api/v1/ticker');
    } finally {
      if (prevBackend === undefined) delete process.env.BACKEND_URL;
      else process.env.BACKEND_URL = prevBackend;
      if (prevPublic === undefined) delete process.env.NEXT_PUBLIC_API_BASE_URL;
      else process.env.NEXT_PUBLIC_API_BASE_URL = prevPublic;
    }
  });

  it('sends JSON headers, credentials, and Bearer token; parses JSON responses', async () => {
    const origFetch = globalThis.fetch;
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push({ url: String(url), init });
      return new Response(JSON.stringify({ success: true, data: [{ district: 'Thane' }] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    };

    try {
      const res = await apiRequest('/api/test', {
        method: 'POST',
        token: 'jwt-abc',
        body: { ok: true },
      });
      assert.equal(res.success, true);
      assert.equal(calls[0].url, '/api/test');
      assert.equal(calls[0].init.credentials, 'same-origin');
      assert.equal(calls[0].init.headers.Authorization, 'Bearer jwt-abc');
      assert.equal(calls[0].init.headers['Content-Type'], 'application/json');
      assert.equal(calls[0].init.body, '{"ok":true}');
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('retries idempotent GET once on 503 and throws ApiError without retrying 403', async () => {
    const origFetch = globalThis.fetch;
    let attempts = 0;

    globalThis.fetch = async () => {
      attempts += 1;
      if (attempts === 1) {
        return new Response(JSON.stringify({ detail: 'Transient outage' }), { status: 503 });
      }
      return new Response(JSON.stringify({ status: 'success', items: [], is_live: false, total_items: 0, provenance: 'synthetic' }), {
        status: 200,
      });
    };

    try {
      const ticker = await getTickerItems();
      assert.equal(attempts, 2);
      assert.deepEqual(ticker.items, []);

      attempts = 0;
      globalThis.fetch = async () => {
        attempts += 1;
        return new Response(JSON.stringify({ detail: 'District forbidden' }), { status: 403 });
      };

      await assert.rejects(
        () => getSourceDetailById('clipping', 'CLIP-1'),
        (err) => err instanceof ApiError && err.status === 403 && err.message === 'District forbidden'
      );
      assert.equal(attempts, 1, 'Must not retry non-retryable 403 errors');
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('handles network failures cleanly via apiSafe and returns empty arrays cleanly', async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = async () => {
      throw new TypeError('Failed to fetch');
    };

    try {
      const safe = await apiSafe('/api/v1/alerts/active', { retries: 0 });
      assert.equal(safe.ok, false);
      assert.equal(safe.isNetworkError, true);
      assert.equal(safe.error, 'Failed to fetch');

      globalThis.fetch = async () =>
        new Response(JSON.stringify({ success: true, data: [] }), { status: 200 });
      const empty = await getDistrictPointsLost();
      assert.deepEqual(empty.data, []);
    } finally {
      globalThis.fetch = origFetch;
    }
  });
});

it('keeps sign-in and authenticated requests on the MCC origin when a public base is set', async () => {
  const previous = process.env.NEXT_PUBLIC_API_BASE_URL;
  const original = globalThis.fetch;
  const urls = [];
  try {
    process.env.NEXT_PUBLIC_API_BASE_URL = 'https://other.invalid';
    globalThis.fetch = async (url) => {
      urls.push(String(url));
      return Response.json({ success: true });
    };
    await apiRequest('/api/auth/login', { method: 'POST', body: {} });
    await apiRequest('/api/v1/copilot/memory', { token: 'test' });
    assert.deepEqual(urls, ['/api/auth/login', '/api/v1/copilot/memory']);
  } finally {
    globalThis.fetch = original;
    if (previous === undefined) delete process.env.NEXT_PUBLIC_API_BASE_URL;
    else process.env.NEXT_PUBLIC_API_BASE_URL = previous;
  }
});
