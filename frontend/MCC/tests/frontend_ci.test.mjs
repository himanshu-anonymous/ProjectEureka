import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const workflow = readFileSync(new URL('../../../.github/workflows/frontend-ci.yml', import.meta.url), 'utf8');
const [quality, lighthouse] = workflow.split(/^  lighthouse:/m);

test('frontend tests are mandatory and the build artifact excludes private files', () => {
  assert.match(quality, /^\s*run: npm test$/m);
  assert.ok(quality.includes('run: test -s .next/BUILD_ID'));
  const upload = quality.split('uses: actions/upload-artifact@')[1];
  assert.match(upload, /include-hidden-files: true/);
  assert.match(upload, /if-no-files-found: error/);
  const paths = upload.split(/\r?\n/).map(line => line.trim());
  assert.ok(paths.includes('frontend/MCC/.next'));
  for (const pattern of ['cache/**', '**/.env*', '**/.npmrc', '**/secrets*', '**/*.pem', '**/*.key']) {
    assert.ok(paths.includes('!frontend/MCC/.next/' + pattern), 'Missing exclusion for ' + pattern);
  }
});

test('Lighthouse reports stay local until GitHub archives them', () => {
  const { ci } = JSON.parse(readFileSync(new URL('../lighthouserc.json', import.meta.url), 'utf8'));
  assert.equal(ci.upload.target, 'filesystem');
  assert.equal(ci.upload.outputDir, 'lhci-reports');
  assert.ok(lighthouse.includes('uses: actions/upload-artifact@'));
  assert.ok(lighthouse.includes('path: frontend/MCC/' + ci.upload.outputDir + '/'));
  assert.match(lighthouse, /if-no-files-found: error/);
});
