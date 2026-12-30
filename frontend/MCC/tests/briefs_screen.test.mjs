import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { draftBrief, getBriefs, getBriefText, reviewBrief } from '../src/api/briefs.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('department briefs', () => {
  it('asks the brief service for the list, a draft, a review and the text', async () => {
    const calls = [];
    globalThis.fetch = async (url, options) => {
      calls.push([String(url), options.method, options.body && JSON.parse(options.body)]);
      return new Response(String(url).includes('/text') ? 'Press brief\n' : '{}');
    };
    await getBriefs({ period: 'daily', department: '', status: 'draft', page: 2 });
    await draftBrief('DEPT-HOME', 'weekly');
    await reviewBrief('a1', 'reject', 'Wrong department', 't1');
    assert.equal(await getBriefText('a1', 'mr'), 'Press brief\n');
    assert.deepEqual(calls, [
      ['/api/v1/briefs?period=daily&status=draft&page=2', 'GET', undefined],
      ['/api/v1/briefs/draft', 'POST', { department_code: 'DEPT-HOME', period: 'weekly' }],
      ['/api/v1/briefs/a1/review', 'POST', { decision: 'reject', note: 'Wrong department', seen: 't1' }],
      ['/api/v1/briefs/a1/text?lang=mr', 'GET', undefined],
    ]);
  });

  it('never returns an error page as the text of a brief', async () => {
    globalThis.fetch = async () => new Response('{"detail":"Only an approved brief may be shared."}', { status: 409 });
    await assert.rejects(getBriefText('a1', 'en'), { status: 409 });
  });

  it('refuses requests without a signed-in officer before calling the backend', () => {
    const route = read('app/api/forwardToApi.ts');
    assert.ok(route.indexOf('status: 401') > 0 && route.indexOf('status: 401') < route.indexOf('await fetch('));
    assert.ok(read('app/api/v1/briefs/[[...path]]/route.ts').includes("forwardToApi('/api/v1/briefs')"));
  });

  const screen = read('components/portal/BriefsScreen.tsx');

  it('has every label in Marathi', () => {
    const [english, marathi] = ['en', 'mr'].map((name) => {
      const start = screen.indexOf(`  ${name}: {`);
      const block = screen.slice(start, screen.indexOf('\n  },', start));
      return [...block.matchAll(/(?:^|, |\n    )(\w+): '/g)].map((match) => match[1]);
    });
    assert.ok(english.length > 50);
    assert.deepEqual(marathi, english);
  });

  it('opens each number on its own', () => {
    assert.ok(screen.includes('toggle(place + name, ids)') && screen.includes('const place = `${lang}:${sentence.key}:`'));
  });

  it('speaks Marathi for dates, server errors and printing', () => {
    const router = fs.readFileSync(path.join(SRC, '..', '..', '..', 'backend/src/eureka/api/routers/briefs_router.py'), 'utf8');
    const details = [...router.matchAll(/detail="([^"]+)"/g)].map((match) => match[1]);
    const known = details.filter((detail) => !['Unknown department.', 'Only an approved brief may be shared.'].includes(detail));
    assert.ok(known.length >= 6);
    for (const detail of known) assert.ok(screen.includes(`'${detail}':`), detail);
    assert.ok(!screen.includes("toLocaleString('en-IN'"));
    assert.ok(screen.includes("print: 'प्रिंट करा'"));
  });

  it('shares only approved briefs, marks the rest and links only web addresses', () => {
    assert.match(screen, /\{approved && \([\s\S]*?copy\('en'\)[\s\S]*?window\.print\(\)/);
    assert.ok(screen.includes('{approved ? shared : mark}'));
    assert.ok(screen.includes('/^https?:\\/\\//i.test(story.source_url'));
    assert.ok(!screen.includes('dangerouslySetInnerHTML'));
    for (const state of ['text.off', 'text.none', "'denied'", "'unavailable'", 'no_stories']) assert.ok(screen.includes(state), state);
  });
});
