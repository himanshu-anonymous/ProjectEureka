import { afterEach, beforeEach, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';

register('./support/alias-loader.mjs', import.meta.url);

const { NextRequest } = await import('next/server.js');
const { signAuthToken } = await import('../src/lib/jwt.ts');
const { MOCK_USERS } = await import('../src/lib/serverData.ts');
const api = (path) => import(`../src/app/api/${path}/route.ts`);
const districts = await api('districts');
const overview = await api('dashboard/overview');
const incidents = await api('crisis/incidents');
const ocr = await api('ocr/stream');
const copilot = await api('v1/copilot/[...path]');
const stgnn = await api('v1/predictive/stgnn');
const webauthn = await api('v1/auth/webauthn/[...action]');
const transcription = await api('v1/transcription/stream');
const sources = await api('v1/sources/[type]/[id]');
const hoardings = await api('v1/hoardings');
const activity = await api('v1/activity');

const savedEnv = { ...process.env };
const savedFetch = globalThis.fetch;
let calls;

beforeEach(() => {
  delete process.env.NEXT_PUBLIC_MCC_DEMO_DATA;
  calls = [];
  backendDown();
});
afterEach(() => {
  process.env = { ...savedEnv };
  globalThis.fetch = savedFetch;
});

const stub = (reply) => {
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), authorization: new Headers(init.headers).get('authorization') });
    return reply(String(url));
  };
};
const backendDown = () => stub(() => { throw new TypeError('fetch failed'); });
const backendReplies = (body, status = 200) => stub(() => Response.json(body, { status }));

const request = async (path, { user, method = 'GET', body } = {}) =>
  new NextRequest(`http://localhost${path}`, {
    method,
    headers: user ? { cookie: `maha_auth_token=${await signAuthToken(MOCK_USERS[user].user)}` } : {},
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
const read = async (response) => ({ status: response.status, body: await response.json() });

const row = (district, overrides = {}) => ({
  district,
  raw_metrics: { total_releases: 12, net_sentiment: 0.2, crisis_resolution_rate: '80%' },
  pillar_scores: { volume: 20, sentiment: 21, crisis_sla: 24 },
  total_index: 65,
  ...overrides,
});
const unknownScores = {
  raw_metrics: { total_releases: 3, net_sentiment: null },
  pillar_scores: { volume: 5, sentiment: null, crisis_sla: null },
  total_index: null,
};
const ticket = (district, districtCode) => ({ id: `t-${districtCode}`, district, districtCode, severity: 'High', source_status: 'live' });

const FEEDS = [
  ['districts', districts, '/api/districts', { leaderboard: [row('Palghar'), row('Thane')] }],
  ['overview', overview, '/api/dashboard/overview', { leaderboard: [row('Palghar'), row('Thane')] }],
  ['incidents', incidents, '/api/crisis/incidents', [ticket('Palghar', 'MH-03'), ticket('Thane', 'MH-04')]],
];

describe('live feeds', () => {
  for (const [name, route, path, reply] of FEEDS) {
    it(`${name}: no session gets no data`, async () => {
      backendReplies(reply);
      const { status, body } = await read(await route.GET(await request(path)));
      assert.equal(status, 401);
      assert.equal(body.source, 'unavailable');
      assert.equal(calls.length, 0);
    });

    it(`${name}: backend down is unavailable, not sample data`, async () => {
      const { status, body } = await read(await route.GET(await request(path, { user: 'admin' })));
      assert.equal(status, 503);
      assert.equal(body.success, false);
      assert.equal(body.source, 'unavailable');
      assert.ok(body.data === null || body.data.length === 0);
    });

    it(`${name}: a backend refusal keeps its status`, async () => {
      backendReplies({ detail: 'no' }, 403);
      process.env.NEXT_PUBLIC_MCC_DEMO_DATA = 'true';
      const { status, body } = await read(await route.GET(await request(path, { user: 'admin' })));
      assert.equal(status, 403);
      assert.equal(body.source, 'unavailable');
    });

    it(`${name}: sample data needs the demo flag and says so`, async () => {
      process.env.NEXT_PUBLIC_MCC_DEMO_DATA = 'true';
      const { status, body } = await read(await route.GET(await request(path, { user: 'admin' })));
      assert.equal(status, 200);
      assert.equal(body.source, 'demo');
    });

    it(`${name}: live data is fetched with the officer's token`, async () => {
      backendReplies(reply);
      const { status, body } = await read(await route.GET(await request(path, { user: 'admin' })));
      assert.equal(status, 200);
      assert.equal(body.source, 'live_backend');
      assert.match(calls[0].authorization, /^Bearer .+/);
    });
  }

  const assertNoFigures = (rows) => {
    for (const { id, name, nameMr, division, ...figures } of rows) {
      assert.deepEqual(new Set(Object.values(figures)), new Set([null]), `${id} ${name} ${nameMr} ${division}`);
    }
  };

  it('keeps an empty district report live even when demo fallback is enabled', async () => {
    process.env.NEXT_PUBLIC_MCC_DEMO_DATA = 'true';
    backendReplies({ status: 'success', evaluated_rows: 0, leaderboard: [] });
    const officer = { user: 'collector_palghar' };
    const list = await read(await districts.GET(await request('/api/districts', officer)));
    assert.equal(list.status, 200);
    assert.equal(list.body.source, 'live_backend');
    assert.deepEqual(list.body.data.map((item) => item.name), ['Palghar']);
    assertNoFigures(list.body.data);
    const totals = await read(await overview.GET(await request('/api/dashboard/overview', officer)));
    assert.equal(totals.status, 200);
    assert.equal(totals.body.source, 'live_backend');
    assert.deepEqual(totals.body.data, {
      districtCount: 1, totalReleases: null, sentimentPercent: null, crisisSlaPercent: null,
    });
  });

  it('preserves a missing report endpoint as an unavailable 404 on both feeds', async () => {
    process.env.NEXT_PUBLIC_MCC_DEMO_DATA = 'true';
    backendReplies({ detail: 'Not Found' }, 404);
    for (const [route, path] of [[districts, '/api/districts'], [overview, '/api/dashboard/overview']]) {
      const { status, body } = await read(await route.GET(await request(path, { user: 'admin' })));
      assert.equal(status, 404);
      assert.equal(body.success, false);
      assert.equal(body.source, 'unavailable');
    }
  });

  it('distinguishes empty and malformed reports in the dashboard store', async () => {
    const { useDashboardStore } = await import('../src/stores/dashboardStore.ts');
    for (const [report, source] of [[{ leaderboard: [] }, 'live_backend'], [{}, 'unavailable']]) {
      backendReplies(report);
      const response = await districts.GET(await request('/api/districts', { user: 'admin' }));
      stub(() => response);
      await useDashboardStore.getState().fetchDistricts();
      const state = useDashboardStore.getState();
      assert.equal(state.districts.length, source === 'unavailable' ? 0 : 36);
      assertNoFigures(state.districts);
      assert.equal(state.districtsSource, source);
      assert.equal(state.districtsFetchedAt === null, source === 'unavailable');
    }
  });

  it('query parameters cannot widen the scope', async () => {
    const query = '?role=dg_admin&district=Thane&district_code=MH-04&division=All';
    backendReplies(FEEDS[0][3]);
    const live = await read(await districts.GET(await request(`/api/districts${query}`, { user: 'collector_palghar' })));
    assert.deepEqual(live.body.data.map((item) => item.name), ['Palghar']);

    backendReplies(FEEDS[2][3]);
    const tickets = await read(await incidents.GET(await request(`/api/crisis/incidents${query}`, { user: 'collector_palghar' })));
    assert.deepEqual(tickets.body.data.map((item) => item.district), ['Palghar']);

    backendReplies({ leaderboard: [row('Palghar'), row('Thane', { raw_metrics: { total_releases: 900 } })] });
    const totals = await read(await overview.GET(await request(`/api/dashboard/overview${query}`, { user: 'collector_palghar' })));
    assert.doesNotMatch(JSON.stringify(totals.body), /900|912|Thane/);
  });

  it('keeps unknown scores null', async () => {
    backendReplies({ leaderboard: [row('Palghar', unknownScores)] });
    const { body } = await read(await districts.GET(await request('/api/districts', { user: 'admin' })));
    const [palghar] = body.data;
    assert.equal(palghar.releases, 3);
    for (const field of ['rank', 'cpi', 'sentiment', 'crisisSLA', 'sentimentScore', 'crisisScore']) {
      assert.equal(palghar[field], null, field);
    }
  });

  it('the OCR feed has no live source, so it is unavailable', async () => {
    assert.equal((await ocr.GET(await request('/api/ocr/stream'))).status, 401);
    const { status, body } = await read(await ocr.GET(await request('/api/ocr/stream', { user: 'admin' })));
    assert.equal(status, 503);
    assert.deepEqual(body.data, []);
    process.env.NEXT_PUBLIC_MCC_DEMO_DATA = 'true';
    const own = await read(await ocr.GET(await request('/api/ocr/stream?district=Thane', { user: 'collector_palghar' })));
    assert.equal(own.body.source, 'demo');
    assert.ok(own.body.data.every((item) => item.district === 'Palghar'));
  });
});

describe('copilot proxy', () => {
  const call = async (path, options) =>
    copilot[options.method](await request(`/api/v1/copilot/${path}`, options), { params: Promise.resolve({ path: [path] }) });
  const ask = (options) => call('query', { method: 'POST', body: { query: 'Rank all 36 districts by score' }, ...options });
  const answer = (stream) => {
    const events = stream.split('\n').filter((line) => line.startsWith('data:')).map((line) => JSON.parse(line.slice(5)));
    return { text: events.map((event) => event.text || '').join(''), done: events.at(-1) };
  };

  it('needs a session', async () => {
    assert.equal((await ask({})).status, 401);
    assert.equal((await call('memory', { method: 'DELETE' })).status, 401);
    assert.equal(calls.length, 0);
  });

  for (const [name, setUp] of [['down', backendDown], ['failing', () => backendReplies({}, 500)]]) {
    it(`gives no numbers when the backend is ${name}`, async () => {
      setUp();
      const { text, done } = answer(await (await ask({ user: 'admin' })).text());
      assert.equal(done.source_status, 'unavailable');
      assert.deepEqual(done.claims, []);
      assert.doesNotMatch(text + JSON.stringify(done.view_spec ?? ''), /\d{2}/);
    });
  }

  it('reports a failed delete or feedback as an error', async () => {
    const forget = () => call('memory', { method: 'DELETE', user: 'admin' });
    const feedback = () => call('feedback', { method: 'POST', user: 'admin', body: { run_id: 'r', rating: 'thumbs_up' } });
    for (const send of [forget, feedback]) {
      backendDown();
      assert.equal((await send()).status, 503);
      backendReplies({}, 500);
      assert.equal((await send()).status, 502);
      backendReplies({ status: 'success' });
      assert.equal((await send()).status, 200);
    }
    backendReplies({ status: 'failed' });
    assert.equal((await forget()).status, 502);
  });

  it('passes a live answer through unchanged', async () => {
    const live = 'event: done\ndata: {"source_status":"partial"}\n\n';
    stub(() => new Response(live, { headers: { 'content-type': 'text/event-stream' } }));
    assert.equal(await (await ask({ user: 'collector_palghar' })).text(), live);
    assert.match(calls[0].authorization, /^Bearer .+/);
  });
});

describe('STGNN proxy', () => {
  const get = async (query = '', user = 'admin') =>
    read(await stgnn.GET(await request(`/api/v1/predictive/stgnn${query}`, { user })));
  const matrix = [
    { district_code: 'MH-03', district_name: 'Palghar', risk_score: 0.1 },
    { district_code: 'MH-04', district_name: 'Thane', risk_score: 0.2 },
  ];

  it('passes the upstream source status through', async () => {
    for (const source_status of ['live', 'partial', 'unavailable', 'degraded']) {
      backendReplies({ source_status, district_risk_matrix: matrix });
      assert.equal((await get()).body.source_status, source_status);
    }
    backendReplies({ district_risk_matrix: matrix });
    assert.equal((await get()).body.source_status, 'unavailable');
  });

  it('passes the status of a single-district forecast through', async () => {
    const done = {
      source_status: 'unavailable',
      evidence_pack: { items: [{ id: 'E_forecast_1', data: { diffusion_risk_index: 0.3 } }] },
    };
    stub((url) =>
      url.includes('/copilot/query') ? new Response(`event: done\ndata: ${JSON.stringify(done)}\n\n`) : Response.json({}, { status: 404 })
    );
    const { body } = await get('?probe_copilot=1&district_code=MH-03');
    assert.equal(body.district_risk_matrix.length, 1);
    assert.equal(body.source_status, 'unavailable');
    assert.equal(body.district_risk_matrix[0].forecasted_volume_6h, null);
  });

  it('gives no forecast when down, signed out or out of scope', async () => {
    const down = await get();
    assert.equal(down.body.source_status, 'unavailable');
    assert.deepEqual(down.body.district_risk_matrix, []);
    assert.equal((await stgnn.GET(await request('/api/v1/predictive/stgnn'))).status, 401);
    assert.equal((await get('?district_code=MH-04', 'collector_palghar')).status, 403);
    backendReplies({ source_status: 'live', district_risk_matrix: matrix });
    assert.deepEqual((await get('', 'collector_palghar')).body.district_risk_matrix.map((item) => item.district_code), ['MH-03']);
  });
});

describe('WebAuthn proxy', () => {
  const verify = async () =>
    webauthn.POST(await request('/api/v1/auth/webauthn/login/verify', { method: 'POST', body: {} }), {
      params: Promise.resolve({ action: ['login', 'verify'] }),
    });

  it('keeps the upstream status code', async () => {
    for (const status of [200, 400, 401, 503]) {
      backendReplies({ detail: 'x' }, status);
      assert.equal((await verify()).status, status);
    }
    backendDown();
    assert.equal((await verify()).status, 502);
  });
});

describe('routes that forward the session token', () => {
  const ROUTES = [
    ['transcription', (r) => transcription.GET(r), '/api/v1/transcription/stream'],
    ['source detail', (r) => sources.GET(r, { params: Promise.resolve({ type: 'clipping', id: 'CLIP-1' }) }), '/api/v1/sources/clipping/CLIP-1'],
    ['activity', (r) => activity.GET(r), '/api/v1/activity'],
    ['hoardings', (r) => hoardings.GET(r), '/api/v1/hoardings?district_code=MH-04'],
  ];

  for (const [name, get, path] of ROUTES) {
    it(name, async () => {
      backendReplies({ status: 'success' });
      assert.equal((await get(await request(path))).status, 401);
      assert.equal(calls.length, 0);

      assert.equal((await get(await request(path, { user: 'collector_thane' }))).status, 200);
      assert.match(calls[0].authorization, /^Bearer .+/);

      backendReplies({ detail: 'Outside your district.' }, 403);
      assert.equal((await get(await request(path, { user: 'collector_palghar' }))).status, 403);

      backendDown();
      const down = await get(await request(path, { user: 'admin' }));
      assert.ok([502, 503].includes(down.status), String(down.status));
    });
  }
});
