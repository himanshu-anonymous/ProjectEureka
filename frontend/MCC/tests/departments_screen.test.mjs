import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { changeInShare, getDepartment, getDepartments } from '../src/api/departments.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const screen = fs.readFileSync(path.join(SRC, 'components/portal/DepartmentsScreen.tsx'), 'utf8');
const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('departments screen', () => {
  it('asks for the list and for one department with the chosen period', async () => {
    const urls = [];
    globalThis.fetch = async (url) => {
      urls.push(String(url));
      return new Response('{}');
    };
    await getDepartments(7);
    await getDepartment('DEPT-HOME', 90);
    assert.ok(urls[0].endsWith('/api/v1/departments?days=7'));
    assert.ok(urls[1].endsWith('/api/v1/departments/DEPT-HOME?days=90'));
  });

  it('compares two periods only when both have enough stories', () => {
    assert.equal(changeInShare({ negative_share: 0.6, previous_negative_share: 0.45 }), 15);
    assert.equal(changeInShare({ negative_share: 0.6, previous_negative_share: null }), null);
    assert.equal(changeInShare({ negative_share: null, previous_negative_share: 0 }), null);
  });

  it('has every label in Marathi', () => {
    const [english, marathi] = ['en', 'mr'].map((name) => {
      const block = screen.slice(screen.indexOf(`  ${name}: {`), screen.indexOf('\n  },', screen.indexOf(`  ${name}: {`)));
      return [...block.matchAll(/(?:^|, |\n    )(\w+): '/g)].map((match) => match[1]);
    });
    assert.ok(english.length > 30);
    assert.deepEqual(marathi, english);
  });

  it('says when tagging is off, nothing is tagged, data is short or the service is down', () => {
    for (const label of ['text.off', 'text.nothing', 'text.noNews', 'text.few', 'text.noBefore', 'text.failed', 'text.untagged']) assert.ok(screen.includes(label), label);
  });
});
