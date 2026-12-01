import http from 'node:http';
import net from 'node:net';
import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';

const HOST = '127.0.0.1';

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, HOST, () => {
      const address = srv.address();
      const port = typeof address === 'object' && address ? address.port : 0;
      srv.close((err) => (err ? reject(err) : resolve(port)));
    });
  });
}

function startMockBackend() {
  const received = [];
  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const bodyText = Buffer.concat(chunks).toString('utf8');
    const urlPath = (req.url || '/').split('?')[0];

    received.push({
      method: req.method,
      url: req.url,
      path: urlPath,
      hasAuth: Boolean(req.headers.authorization),
    });

    if (urlPath === '/api/v1/transcription/stream') {
      res.writeHead(200, {
        'Content-Type': 'text/event-stream',
        'Cache-Control': 'no-cache',
      });
      res.write('data: {"id":"TX-MOCK-1","speaker":"Mock Feed","text":"Live transcription chunk"}\n\n');
      res.end();
      return;
    }

    const routes = {
      'GET /api/dashboard/overview': {
        compositeScore: 91.4,
        activeIncidentsCount: 7,
        sentimentRatio: 88,
        biometricPercent: 94.2,
        avgTAT: '12.5m',
        isLiveData: true,
      },
      'GET /api/districts': {
        districts: [
          {
            id: 'mumbai',
            name: 'Mumbai City',
            nameEn: 'Mumbai City',
            nameMr: 'Mumbai City',
            division: 'Konkan',
            score: 92.5,
            sentiment: 89,
          },
        ],
      },
      'GET /api/districts/points-lost': {
        districts: [{ id: 'thane', name: 'Thane', pointsLost: 4 }],
      },
      'GET /api/crisis/incidents': {
        incidents: [
          {
            id: 'INC-LIVE-1',
            district: 'Mumbai City',
            districtId: 'mumbai',
            severity: 'High',
            status: 'Active',
            summary: 'Mock Backend Live Crisis Alert',
            summaryEn: 'Mock Backend Live Crisis Alert',
            timestamp: '2m ago',
            channel: 'Print',
            confidence: 97,
          },
        ],
      },
      'POST /api/crisis/incidents/INC-LIVE-1/action': {
        ok: true,
        id: 'INC-LIVE-1',
        status: 'Resolved',
        action: 'authorize',
      },
      'GET /api/news': {
        items: [
          {
            id: 'NEWS-LIVE-1',
            title: 'Live Mock Backend News Bulletin',
            district: 'Mumbai',
            sentiment: 'Positive',
            source: 'PTI',
            publishedAt: '2026-12-01T12:00:00Z',
          },
        ],
      },
      'GET /api/ocr/stream': {
        records: [
          {
            id: 'OCR-LIVE-1',
            publication: 'Loksatta',
            headline: 'Live Mock OCR Clipping',
            sentiment: 'Positive',
            district: 'Mumbai',
          },
        ],
      },
      'GET /api/departments/daily-report': {
        reportDate: '2026-12-01',
        totalEntries: 42,
        districtSummary: [{ district: 'Mumbai', publications: 14, hoardings: 8 }],
      },
      'GET /api/v1/ticker': {
        items: [
          {
            id: 'TKR-MOCK-1',
            text: 'LIVE BACKEND TICKER ITEM: 94% SLA COMPLIANCE',
            severity: 'info',
          },
        ],
      },
      'GET /api/v1/hoardings': {
        hoardings: [
          {
            id: 'HRD-MOCK-1',
            title: 'Mock Live Hoarding Campaign',
            district: 'Mumbai',
            agency: 'DGIPR',
            status: 'Active',
          },
        ],
      },
      'GET /api/v1/sources/clipping/CLIP-LIVE-1': {
        id: 'CLIP-LIVE-1',
        type: 'clipping',
        title: 'Mock Live Clipping Detail',
        body: 'Verified full text from mock external backend.',
        source: 'Sakal',
        timestamp: '2026-12-01T12:00:00Z',
      },
      'POST /api/v1/copilot/chat': {
        reply: 'Mock Copilot response from configured backend',
        role: 'assistant',
        bodyEcho: Boolean(bodyText),
      },
      'GET /api/v1/districts/MH-04/positions': {
        status: 'success',
        district_code: 'MH-04',
        total_positions: 2,
        provenance: 'live',
        positions: [{ id: 'POS-1', office: 'DIO Thane', compliant: true }],
      },
      'GET /api/v1/auth/webauthn/credentials': {
        credentials: [{ id: 'cred-mock-1', deviceName: 'Mock Security Key' }],
      },
    };

    const key = `${req.method} ${urlPath}`;
    const payload = routes[key];
    if (payload) {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify(payload));
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ error: `Mock route not implemented: ${key}` }));
  });

  return new Promise((resolve) => {
    server.listen(0, HOST, () => {
      const addr = server.address();
      const port = typeof addr === 'object' && addr ? addr.port : 0;
      resolve({
        port,
        baseUrl: `http://${HOST}:${port}`,
        received,
        close: () => new Promise((r) => server.close(() => r())),
      });
    });
  });
}

async function waitForServer(url, timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`${url}/login`, { redirect: 'manual' });
      if (res.status < 500) return;
    } catch {
      // Wait for boot
    }
    await new Promise((r) => setTimeout(r, 350));
  }
  throw new Error(`Next.js server at ${url} did not become ready within ${timeoutMs}ms`);
}

function startNextServer(port, extraEnv = {}) {
  const nextBin = 'node_modules/next/dist/bin/next';
  const child = spawn(process.execPath, [nextBin, 'start', '-p', String(port), '-H', HOST], {
    cwd: process.cwd(),
    env: {
      ...process.env,
      ...extraEnv,
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', (d) => {
    logs += d.toString();
  });
  child.stderr.on('data', (d) => {
    logs += d.toString();
  });
  return {
    getLogs: () => logs,
    stop: async () => {
      if (!child.killed) {
        child.kill('SIGTERM');
        await new Promise((resolve) => {
          const t = setTimeout(() => {
            child.kill('SIGKILL');
            resolve();
          }, 3000);
          child.once('exit', () => {
            clearTimeout(t);
            resolve();
          });
        });
      }
    },
  };
}

async function main() {
  const mock = await startMockBackend();
  const [livePort, soloPort] = await Promise.all([getFreePort(), getFreePort()]);
  const liveBase = `http://${HOST}:${livePort}`;
  const soloBase = `http://${HOST}:${soloPort}`;

  const nextLive = startNextServer(livePort, { BACKEND_URL: mock.baseUrl });
  const nextStandalone = startNextServer(soloPort, { BACKEND_URL: '' });

  try {
    await Promise.all([waitForServer(liveBase), waitForServer(soloBase)]);

    const loginRes = await fetch(`${liveBase}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'admin', pin: '8842' }),
    });
    assert.equal(loginRes.status, 200, 'Expected /api/auth/login to return 200');
    const loginJson = await loginRes.json();
    assert.equal(loginJson.success, true, 'Expected loginJson.success to be true');

    const cookieHeader =
      (loginRes.headers.getSetCookie?.() || []).map((c) => c.split(';')[0]).join('; ') ||
      loginRes.headers.get('set-cookie')?.split(';')[0] ||
      '';
    assert.ok(cookieHeader.includes('maha_auth_token='), 'Expected HttpOnly session cookie');

    const liveProbes = [
      { path: '/api/dashboard/overview', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/districts', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/districts/points-lost', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/crisis/incidents', method: 'GET', expectSource: 'live_backend' },
      {
        path: '/api/crisis/incidents/INC-LIVE-1/action',
        method: 'POST',
        body: { action: 'authorize' },
        expectSource: 'live_backend',
      },
      { path: '/api/news', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/ocr/stream', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/departments/daily-report', method: 'GET', expectSource: 'live_backend' },
      { path: '/api/v1/ticker', method: 'GET' },
      { path: '/api/v1/hoardings', method: 'GET' },
      { path: '/api/v1/sources/clipping/CLIP-LIVE-1', method: 'GET' },
      { path: '/api/v1/copilot/chat', method: 'POST', body: { query: 'Status summary?' } },
      { path: '/api/v1/districts/MH-04/positions', method: 'GET' },
      { path: '/api/v1/auth/webauthn/credentials', method: 'GET' },
      { path: '/api/v1/transcription/stream', method: 'GET' },
    ];

    for (const probe of liveProbes) {
      const headers = { Cookie: cookieHeader };
      if (probe.body) headers['Content-Type'] = 'application/json';
      const r = await fetch(`${liveBase}${probe.path}`, {
        method: probe.method,
        headers,
        body: probe.body ? JSON.stringify(probe.body) : undefined,
      });
      assert.equal(r.status, 200, `Expected HTTP 200 on ${probe.method} ${probe.path}, got ${r.status}`);
      if (probe.expectSource) {
        const json = await r.json();
        assert.equal(json.source, probe.expectSource, `Expected ${probe.expectSource} on ${probe.path}`);
      } else {
        await r.text();
      }
    }

    assert.ok(mock.received.length >= 16, `Expected >= 16 upstream calls, got ${mock.received.length}`);
    assert.ok(
      mock.received.every((r) => r.hasAuth),
      `Missing Bearer auth header on: ${mock.received.filter((r) => !r.hasAuth).map((r) => r.url).join(', ')}`
    );

    const uiRoutes = [
      '/',
      '/login',
      '/dashboard',
      '/crisis',
      '/districts',
      '/advertisements',
      '/live-events',
      '/reports',
      '/settings',
    ];
    for (const route of uiRoutes) {
      const rAuth = await fetch(`${soloBase}${route}`, { headers: { Cookie: cookieHeader }, redirect: 'manual' });
      const expected = route === '/login' ? 307 : 200;
      assert.equal(rAuth.status, expected, `Expected ${expected} for authenticated ${route}, got ${rAuth.status}`);
    }

    for (const fallbackPath of [
      '/api/dashboard/overview',
      '/api/districts',
      '/api/crisis/incidents',
      '/api/news',
      '/api/departments/daily-report',
      '/api/v1/ticker',
      '/api/v1/hoardings',
    ]) {
      const rSolo = await fetch(`${soloBase}${fallbackPath}`);
      assert.equal(rSolo.status, 200, `Expected 200 fallback on ${fallbackPath}, got ${rSolo.status}`);
      await rSolo.json();
    }

    console.log(
      `Runtime smoke verification passed: ${liveProbes.length} live proxy routes (${mock.received.length} authed upstream calls), ${uiRoutes.length} UI routes, and 7 standalone fallback routes.`
    );
  } finally {
    await Promise.all([nextLive.stop(), nextStandalone.stop(), mock.close()]);
  }
}

main().catch((err) => {
  console.error('Runtime smoke verification failed:', err);
  process.exit(1);
});

