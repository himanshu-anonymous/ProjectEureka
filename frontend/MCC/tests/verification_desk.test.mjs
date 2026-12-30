import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { apiRequestRaw } from '../src/api/client.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('verification desk', () => {
  it('sends proof files as a form and lets the browser set the content type', async () => {
    let sent;
    globalThis.fetch = async (_url, options) => {
      sent = options;
      return new Response('{}');
    };
    const form = new FormData();
    form.set('kind', 'image');
    await apiRequestRaw('/api/v1/verification/cases/1/proofs', { method: 'POST', body: form });
    assert.equal(sent.body, form);
    assert.equal(sent.headers['Content-Type'], undefined);
  });

  it('refuses requests without a signed-in officer before calling the backend', () => {
    const route = read('app/api/v1/verification/[...path]/route.ts');
    assert.ok(route.indexOf('status: 401') > 0 && route.indexOf('status: 401') < route.indexOf('await fetch('));
  });
});

describe('copilot answers', () => {
  const drawer = read('components/copilot/CopilotDrawer.tsx');
  it('show the answer without internal details', () => {
    for (const phrase of ['How I answered', 'Verified Governance Findings', 'Inspect Query', 'Tools Called', 'Deterministic OpenUI']) {
      assert.ok(!drawer.includes(phrase), phrase);
    }
  });
  it('mark records that are unverified or samples', () => {
    assert.ok(read('components/copilot/RecordCharts.tsx').includes('item.note'));
  });
});
