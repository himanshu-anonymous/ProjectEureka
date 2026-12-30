import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { answerRumour, reportRumour } from '../src/api/endpoints.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('rumour desk', () => {
  it('sends the report and the answer to the rumour service', async () => {
    const calls = [];
    globalThis.fetch = async (url, options) => {
      calls.push([String(url), options.method, JSON.parse(options.body)]);
      return new Response('{}');
    };
    const report = { claim: 'Schools close tomorrow', district_code: 'MH-07', seen_on: 'whatsapp', link: null, details: '' };
    await reportRumour(report);
    await answerRumour('a1', 'false', 'Schools stay open.');
    assert.ok(calls[0][0].endsWith('/api/v1/rumours') && calls[1][0].endsWith('/api/v1/rumours/a1/answer'));
    assert.deepEqual(calls.map(([, method, body]) => [method, body]), [['POST', report], ['POST', { verdict: 'false', answer: 'Schools stay open.' }]]);
  });

  it('refuses requests without a signed-in officer before calling the backend', () => {
    const route = read('app/api/v1/rumours/[[...path]]/route.ts');
    assert.ok(route.indexOf('status: 401') > 0 && route.indexOf('status: 401') < route.indexOf('await fetch('));
  });

  it('has every label in Marathi and marks samples', () => {
    const desk = read('components/portal/RumourDesk.tsx');
    const [english, marathi] = ['en', 'mr'].map((name) => {
      const block = desk.slice(desk.indexOf(`  ${name}: {`), desk.indexOf('\n  },', desk.indexOf(`  ${name}: {`)));
      return [...block.matchAll(/(?:^|, |\n    )(\w+): '/g)].map((match) => match[1]);
    });
    assert.ok(english.length > 30);
    assert.deepEqual(marathi, english);
    assert.ok(desk.includes('report.sample &&'));
  });
});
