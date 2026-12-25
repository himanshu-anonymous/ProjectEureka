import { afterEach, it } from 'node:test';
import assert from 'node:assert/strict';
import { register } from 'node:module';

register('./support/alias-loader.mjs', import.meta.url);
const client = await import('../src/lib/backendClient.ts');
const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

for (const name of ['getDistrictHoardings', 'getDistrictClippings', 'getDistrictSocial', 'getDistrictTv']) {
  it(`${name} reports an outage or refusal instead of an empty list`, async () => {
    globalThis.fetch = async () => new Response('{}', { status: 500 });
    await assert.rejects(() => client[name]('MH-21'), { status: 503 });
    globalThis.fetch = async () => Response.json({ detail: 'Not your district.' }, { status: 403 });
    await assert.rejects(() => client[name]('MH-21'), { status: 403 });
  });
}
