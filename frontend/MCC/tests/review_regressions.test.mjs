import { it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DISTRICT_FEED_TIMEOUT_MS } from '../src/api/client.ts';

const read = (file) => readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8');

it('waits longer for district data than the proxy waits for the backend', () => {
  const proxyWait = Number(read('lib/backendClient.ts').match(/district-performance', token, (\d+)\)/)[1]);
  assert.ok(DISTRICT_FEED_TIMEOUT_MS > proxyWait);
  assert.match(read('stores/dashboardStore.ts'), /timeoutMs: DISTRICT_FEED_TIMEOUT_MS/);
});

it('marks copilot feedback only after it is saved', () => {
  assert.match(read('components/copilot/CopilotDrawer.tsx'), /await sendCopilotFeedback\([\s\S]*?\);\s*setFeedbackGiven\(/);
});

it('keeps division codes intact when signing copilot claims', () => {
  const route = read('app/api/v1/copilot/[...path]/route.ts');
  const codes = [...route.matchAll(/'(div-[a-z]{3})': '([^']+)'/g)];
  assert.equal(codes.length, 9);
  for (const [, key, claim] of codes) assert.equal(claim, key.toUpperCase());
});
