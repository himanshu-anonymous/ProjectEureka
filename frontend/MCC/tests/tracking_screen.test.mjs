import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { addAnnouncement, getTracking, removeAnnouncement } from '../src/api/tracking.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('before and after screen', () => {
  it('lists, adds and removes through the tracking service', async () => {
    const calls = [];
    globalThis.fetch = async (url, options) => {
      calls.push([String(url), options.method, options.body && JSON.parse(options.body)]);
      return options.method === 'DELETE' ? new Response(null, { status: 204 }) : new Response('{}');
    };
    const body = { title: 'New water scheme', announced_at: '2026-06-15T10:00:00+05:30', window_days: 7, department_code: null, district_code: 'MH-07', source_url: null };
    await getTracking();
    await addAnnouncement(body);
    await removeAnnouncement('a1');
    assert.deepEqual(calls.map(([url, method]) => [url.replace(/^.*(?=\/api\/)/, ''), method]), [
      ['/api/v1/tracking', 'GET'], ['/api/v1/tracking', 'POST'], ['/api/v1/tracking/a1', 'DELETE'],
    ]);
    assert.deepEqual(calls[1][2], body);
  });

  it('has every label in Marathi, marks samples and never claims a cause', () => {
    const screen = read('components/portal/TrackingScreen.tsx');
    const [english, marathi] = ['en', 'mr'].map((name) => {
      const block = screen.slice(screen.indexOf(`  ${name}: {`), screen.indexOf('\n  },', screen.indexOf(`  ${name}: {`)));
      return [...block.matchAll(/(?:^|, |\n    )(\w+): '/g)].map((match) => match[1]);
    });
    assert.ok(english.length > 30);
    assert.deepEqual(marathi, english);
    assert.ok(screen.includes('item.sample &&') && screen.includes('{text.caution}'));
    assert.ok(screen.includes('data.verified_only && ') && screen.includes('{text.verifiedOnly}'));
    assert.doesNotMatch(screen, /caused by|because of/i);
  });
});
