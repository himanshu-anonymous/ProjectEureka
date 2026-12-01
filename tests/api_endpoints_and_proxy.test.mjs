import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  API_ENDPOINTS,
  BACKEND_ENDPOINTS,
  DEFAULT_LOCAL_BACKEND_URL,
  getPublicApiBaseUrl,
  buildPublicApiUrl,
  getBackendBaseUrl,
  hasConfiguredBackendUrl,
  getBackendEndpoint,
  buildBackendUrl,
} from '../src/services/endpoints.ts';

const REPO_ROOT = process.cwd();

describe('Centralized API Endpoints & Pluggable Backend Configuration', () => {
  it('buildPublicApiUrl uses relative /api paths by default and honors NEXT_PUBLIC_API_BASE_URL when set', () => {
    const prev = process.env.NEXT_PUBLIC_API_BASE_URL;
    try {
      delete process.env.NEXT_PUBLIC_API_BASE_URL;
      assert.equal(getPublicApiBaseUrl(), '');
      assert.equal(
        buildPublicApiUrl(API_ENDPOINTS.dashboard.overview, { role: 'dg_admin', empty: '' }),
        '/api/dashboard/overview?role=dg_admin'
      );

      process.env.NEXT_PUBLIC_API_BASE_URL = 'https://gateway.mahagov.example/';
      assert.equal(getPublicApiBaseUrl(), 'https://gateway.mahagov.example');
      assert.equal(
        buildPublicApiUrl(API_ENDPOINTS.crisis.incidents, { district: 'Thane' }),
        'https://gateway.mahagov.example/api/crisis/incidents?district=Thane'
      );
    } finally {
      if (prev === undefined) delete process.env.NEXT_PUBLIC_API_BASE_URL;
      else process.env.NEXT_PUBLIC_API_BASE_URL = prev;
    }
  });

  it('getBackendBaseUrl prioritizes BACKEND_URL, then FASTAPI_BACKEND_URL, then default local URL', () => {
    const prevBackend = process.env.BACKEND_URL;
    const prevFastapi = process.env.FASTAPI_BACKEND_URL;
    try {
      delete process.env.BACKEND_URL;
      delete process.env.FASTAPI_BACKEND_URL;
      assert.equal(hasConfiguredBackendUrl(), false);
      assert.equal(getBackendBaseUrl(), DEFAULT_LOCAL_BACKEND_URL);

      process.env.FASTAPI_BACKEND_URL = 'http://127.0.0.1:9001/';
      assert.equal(hasConfiguredBackendUrl(), true);
      assert.equal(getBackendBaseUrl(), 'http://127.0.0.1:9001');

      process.env.BACKEND_URL = 'api.eureka.example';
      assert.equal(getBackendBaseUrl(), 'https://api.eureka.example');
      assert.equal(
        buildBackendUrl(BACKEND_ENDPOINTS.districtPerformance),
        'https://api.eureka.example/api/v1/reports/district-performance'
      );
      assert.equal(
        getBackendEndpoint(BACKEND_ENDPOINTS.transcriptionStream('tv_marathi_live')).toString(),
        'https://api.eureka.example/api/v1/transcription/stream?channel=tv_marathi_live'
      );
    } finally {
      if (prevBackend === undefined) delete process.env.BACKEND_URL;
      else process.env.BACKEND_URL = prevBackend;
      if (prevFastapi === undefined) delete process.env.FASTAPI_BACKEND_URL;
      else process.env.FASTAPI_BACKEND_URL = prevFastapi;
    }
  });

  it('maps every static API_ENDPOINTS route to a Next.js App Router route.ts handler', () => {
    const routePaths = [
      API_ENDPOINTS.auth.login,
      API_ENDPOINTS.auth.logout,
      API_ENDPOINTS.auth.me,
      API_ENDPOINTS.dashboard.overview,
      API_ENDPOINTS.dashboard.districts,
      API_ENDPOINTS.dashboard.districtPointsLost,
      API_ENDPOINTS.crisis.incidents,
      API_ENDPOINTS.ocr.stream,
      API_ENDPOINTS.news.list,
      API_ENDPOINTS.departments.dailyReport,
      API_ENDPOINTS.v1.ticker,
      API_ENDPOINTS.v1.hoardings,
      API_ENDPOINTS.v1.transcriptionStream,
    ];

    for (const apiPath of routePaths) {
      const relSegments = apiPath.replace(/^\/+/, '').split('/');
      const routeFile = path.join(REPO_ROOT, 'src', 'app', ...relSegments, 'route.ts');
      assert.equal(fs.existsSync(routeFile), true, `Missing route handler for ${apiPath} (${routeFile})`);
    }
  });

  it('ensures BFF route handlers delegate upstream requests through backendAuth/backendClient helpers without hardcoded ports', () => {
    const bffRoutes = [
      'src/app/api/dashboard/overview/route.ts',
      'src/app/api/districts/route.ts',
      'src/app/api/districts/points-lost/route.ts',
      'src/app/api/crisis/incidents/route.ts',
      'src/app/api/crisis/incidents/[id]/action/route.ts',
      'src/app/api/news/route.ts',
      'src/app/api/ocr/stream/route.ts',
      'src/app/api/departments/daily-report/route.ts',
      'src/app/api/v1/ticker/route.ts',
      'src/app/api/v1/hoardings/route.ts',
      'src/app/api/v1/sources/[type]/[id]/route.ts',
      'src/app/api/v1/districts/[code]/[section]/route.ts',
      'src/app/api/v1/copilot/[...path]/route.ts',
      'src/app/api/v1/auth/webauthn/[...action]/route.ts',
      'src/app/api/v1/transcription/stream/route.ts',
    ];

    for (const relPath of bffRoutes) {
      const content = fs.readFileSync(path.join(REPO_ROOT, relPath), 'utf8');
      assert.equal(/127\.0\.0\.1:8000|localhost:8000/.test(content), false, `${relPath} must not hardcode localhost backend port`);
      assert.equal(
        /backendAuth|backendClient|endpoints/.test(content),
        true,
        `${relPath} must route via centralized backend/endpoint helpers`
      );
    }
  });
});

