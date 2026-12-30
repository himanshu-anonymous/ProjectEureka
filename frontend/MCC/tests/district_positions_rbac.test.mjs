import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  BackendHttpError,
  getDistrictPositions,
  mapDistrictSectionError,
} from '../src/lib/districtSectionClient.ts';

const ROOT_DIR = process.cwd();

describe('District Positions RBAC Propagation (401/403)', () => {
  it('getDistrictPositions throws BackendHttpError(403) instead of returning empty 200 payload', async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = async (_input, init) => {
      assert.equal(init?.headers?.Authorization, 'Bearer collector-token');
      assert.equal(init?.cache, 'no-store');
      return new Response(
        JSON.stringify({ detail: 'Access denied for district MH-20' }),
        { status: 403, headers: { 'Content-Type': 'application/json' } }
      );
    };

    try {
      await assert.rejects(
        () => getDistrictPositions('MH-20', 'collector-token'),
        (err) => {
          assert.ok(err instanceof BackendHttpError);
          assert.equal(err.status, 403);
          assert.equal(err.message, 'Access denied for district MH-20');
          const mapped = mapDistrictSectionError(err);
          assert.equal(mapped.status, 403);
          assert.equal(mapped.body.detail, 'Access denied for district MH-20');
          return true;
        }
      );
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('getDistrictPositions throws BackendHttpError(401) on unauthenticated upstream rejection', async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: 'Not authenticated' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      });

    try {
      await assert.rejects(
        () => getDistrictPositions('MH-04'),
        (err) => {
          assert.ok(err instanceof BackendHttpError);
          assert.equal(err.status, 401);
          const mapped = mapDistrictSectionError(err);
          assert.equal(mapped.status, 401);
          assert.equal(mapped.body.detail, 'Not authenticated');
          return true;
        }
      );
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('getDistrictPositions returns live payload on 200 and preserves offline fallback on network error', async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = async () =>
      new Response(
        JSON.stringify({
          status: 'success',
          district_code: 'MH-04',
          total_positions: 1,
          provenance: 'synthetic',
          positions: [{ id: 1, district_code: 'MH-04', category: 'COLLECTOR', person_name: 'Nilesh R. Kelkar' }],
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      );

    try {
      const okData = await getDistrictPositions('MH-04', 'valid-token');
      assert.equal(okData.total_positions, 1);
      assert.equal(okData.positions.length, 1);

      globalThis.fetch = async () => {
        throw new Error('ECONNREFUSED');
      };
      const offlineFallback = await getDistrictPositions('MH-04', 'valid-token');
      assert.equal(offlineFallback.status, 'success');
      assert.equal(offlineFallback.total_positions, 0);
      assert.deepEqual(offlineFallback.positions, []);
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it('Next.js /api/v1/districts/[code]/[section]/route.ts wires resolveFastApiAuth and mapDistrictSectionError', () => {
    const routePath = path.join(ROOT_DIR, 'src', 'app', 'api', 'v1', 'districts', '[code]', '[section]', 'route.ts');
    const routeSrc = fs.readFileSync(routePath, 'utf8');
    assert.ok(routeSrc.includes('resolveFastApiAuth'), 'Route must resolve FastAPI auth from cookies or Bearer header');
    assert.ok(routeSrc.includes('mapDistrictSectionError'), 'Route must propagate 401/403 via mapDistrictSectionError');
    assert.ok(routeSrc.includes('{ status: mapped.status }'), 'Route must return mapped HTTP status instead of hardcoding 500');
  });
});
