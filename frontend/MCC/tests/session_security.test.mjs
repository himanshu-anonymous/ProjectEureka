import { afterEach, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { readFileSync } from 'node:fs';
import { randomBytes, scryptSync } from 'node:crypto';

const src = new URL('../src/', import.meta.url);
register('./support/alias-loader.mjs', import.meta.url);

const { NextRequest } = await import('next/server.js');
const { signAuthToken, verifyAuthToken } = await import('../src/lib/jwt.ts');
const { getFastApiJwtKey } = await import('../src/lib/backendAuth.ts');
const { checkOfficerPin } = await import('../src/lib/officerCredentials.ts');
const { MOCK_USERS, getServerIncidents } = await import('../src/lib/serverData.ts');
const me = await import('../src/app/api/auth/me/route.ts');
const login = await import('../src/app/api/auth/login/route.ts');
const logout = await import('../src/app/api/auth/logout/route.ts');
const incidentAction = await import('../src/app/api/crisis/incidents/[id]/action/route.ts');
const news = await import('../src/app/api/news/route.ts');
const ocr = await import('../src/app/api/ocr/stream/route.ts');
const { middleware } = await import('../src/middleware.ts');

const savedEnv = { ...process.env };
afterEach(() => {
  process.env = { ...savedEnv };
});

const request = (path, { body, cookies = {} } = {}) =>
  new NextRequest(`http://localhost${path}`, {
    method: body ? 'POST' : 'GET',
    headers: { cookie: Object.entries(cookies).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('; ') },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
const sessionFor = async (username) => ({ maha_auth_token: await signAuthToken(MOCK_USERS[username].user) });
const forged = { maha_auth_user: JSON.stringify({ username: 'admin', role: 'dg_admin' }) };

describe('sessions', () => {
  it('never turns the readable user cookie into a session', async () => {
    const response = await me.GET(request('/api/auth/me', { cookies: forged }));
    assert.equal((await response.json()).authenticated, false);
    assert.equal(response.cookies.get('maha_auth_token'), undefined);
    assert.equal((await middleware(request('/login', { cookies: forged }))).headers.get('location'), null);
  });

  it('sends every page to sign-in without a signed session', async () => {
    const location = async (path, cookies) => (await middleware(request(path, { cookies }))).headers.get('location');
    for (const path of ['/', '/dashboard', '/reports']) {
      assert.equal(await location(path, {}), 'http://localhost/login');
      assert.equal(await location(path, forged), 'http://localhost/login');
      assert.equal(await location(path, await sessionFor('admin')), null);
    }
    assert.equal(await location('/login', await sessionFor('admin')), 'http://localhost/');
  });

  it('accepts a signed session', async () => {
    const response = await me.GET(request('/api/auth/me', { cookies: await sessionFor('collector_thane') }));
    assert.equal((await response.json()).user.username, 'collector_thane');
  });

  it('refuses published signing secrets in production', async () => {
    const token = await signAuthToken(MOCK_USERS.admin.user);
    process.env.NODE_ENV = 'production';
    for (const name of ['JWT_SECRET', 'FASTAPI_JWT_SECRET', 'JWT_SECRET_KEY']) delete process.env[name];
    await assert.rejects(() => signAuthToken(MOCK_USERS.admin.user), /JWT_SECRET/);
    assert.equal((await verifyAuthToken(token)).valid, false);
    assert.throws(getFastApiJwtKey, /FASTAPI_JWT_SECRET/);
    process.env.FASTAPI_JWT_SECRET = 'a-private-value';
    assert.ok(getFastApiJwtKey());
  });

  it('drops the backend token on login and logout', async () => {
    const signedIn = await login.POST(request('/api/auth/login', { body: { username: 'admin', pin: 'dev-only-pin' } }));
    assert.equal(signedIn.status, 200);
    for (const response of [signedIn, await logout.POST()]) {
      assert.equal(response.cookies.get('maha_backend_token').value, '');
    }
  });
});

describe('officer credentials', () => {
  it('has no shared PIN in production', async () => {
    process.env.NODE_ENV = 'production';
    process.env.JWT_SECRET = 'a-private-value';
    delete process.env.MCC_OFFICER_PIN_HASHES;
    const response = await login.POST(request('/api/auth/login', { body: { username: 'admin', pin: 'dev-only-pin' } }));
    assert.equal(response.status, 503);
  });

  it('checks each officer against their own hash', () => {
    const salt = randomBytes(16);
    const hash = `${salt.toString('hex')}:${scryptSync('correct horse', salt, 32).toString('hex')}`;
    process.env.MCC_OFFICER_PIN_HASHES = JSON.stringify({ admin: hash });
    assert.equal(checkOfficerPin('admin', 'correct horse'), 'valid');
    assert.equal(checkOfficerPin('admin', 'dev-only-pin'), 'invalid');
    assert.equal(checkOfficerPin('collector_thane', 'correct horse'), 'invalid');
    assert.equal(checkOfficerPin('constructor', 'x'), 'invalid');
    assert.equal(checkOfficerPin(undefined, 'x'), 'invalid');
  });

  it('signs in the demonstration account with its own password only', async () => {
    const salt = randomBytes(16);
    process.env.MCC_OFFICER_PIN_HASHES = JSON.stringify({
      'dev.mankshu': `${salt.toString('hex')}:${scryptSync('correct horse', salt, 32).toString('hex')}`,
    });
    const attempt = (username) =>
      login.POST(request('/api/auth/login', { body: { username, pin: 'correct horse' } }));
    const response = await attempt('Dev.Mankshu');
    assert.equal(response.status, 200);
    assert.equal((await response.json()).user.username, 'dev.mankshu');
    assert.equal((await attempt('admin')).status, 401);
    delete process.env.MCC_OFFICER_PIN_HASHES;
  });

  it('stops guessing after five wrong PINs, for that address only', async () => {
    const attempt = async (pin, address) => {
      const req = request('/api/auth/login', { body: { username: 'collector_palghar', pin } });
      req.headers.set('x-forwarded-for', address);
      return (await login.POST(req)).status;
    };
    for (let i = 0; i < 5; i += 1) assert.equal(await attempt('wrong', '10.0.0.1'), 401);
    assert.equal(await attempt('dev-only-pin', '10.0.0.1'), 429);
    assert.equal(await attempt('dev-only-pin', '10.0.0.2'), 200);
  });

  it('keeps PINs out of code shared with the browser', () => {
    for (const file of ['lib/serverData.ts', 'components/portal/LoginScreen.tsx', 'components/portal/ProfileScreen.tsx']) {
      assert.doesNotMatch(readFileSync(new URL(file, src), 'utf8'), /\bpin:? ?\(?['"]\d{4,}/i, file);
    }
  });
});

describe('routes that change shared data', () => {
  const incident = getServerIncidents().find((item) => item.district === 'Palghar');
  const act = (cookies, body = { action: 'authorize', role: 'dg_admin', username: 'admin' }) =>
    incidentAction.POST(request('/action', { body, cookies }), { params: Promise.resolve({ id: incident.id }) });

  it('need a verified session', async () => {
    assert.equal((await act(forged)).status, 401);
    assert.equal((await news.POST(request('/api/news', { body: {}, cookies: forged }))).status, 401);
    assert.equal((await ocr.POST(request('/api/ocr/stream', { body: {}, cookies: forged }))).status, 401);
  });

  it('take the role and district from the session, not the body', async () => {
    assert.equal((await act(await sessionFor('operator_konkan'))).status, 403);
    assert.equal((await act(await sessionFor('collector_thane'))).status, 403);
  });

  it('do not claim that a sample incident was published', async () => {
    const response = await act(await sessionFor('collector_palghar'));
    assert.equal(response.status, 200);
    assert.match((await response.json()).message, /Nothing has been published/);
  });
});
