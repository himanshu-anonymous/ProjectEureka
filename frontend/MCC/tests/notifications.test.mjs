import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { getAlertInbox, markAlertRead, markAllAlertsRead } from '../src/api/alerts.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');
const realFetch = globalThis.fetch;

it('is no longer announced as a page of samples', () => {
  const routes = read('components/layout/DashboardLayout.tsx').match(/SAMPLE_DATA_ROUTES = \[([\s\S]*?)\]/)[1];
  assert.doesNotMatch(routes, /notifications|departments|briefs|tracking/);
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

describe('notifications', () => {
  it('reads the inbox and marks alerts through the alert service', async () => {
    const calls = [];
    globalThis.fetch = async (url, options) => {
      calls.push(`${options.method} ${url}`);
      return new Response('{}');
    };
    await getAlertInbox();
    await getAlertInbox('all');
    await markAlertRead('a1');
    await markAllAlertsRead();
    assert.deepEqual(calls, [
      'GET /api/v1/alerts/inbox?status=open', 'GET /api/v1/alerts/inbox?status=all',
      'POST /api/v1/alerts/inbox/a1/read', 'POST /api/v1/alerts/inbox/read-all',
    ]);
  });

  it('shows only stored alerts, with every label in Marathi', () => {
    const screen = read('components/portal/NotificationsScreen.tsx');
    assert.ok(!screen.includes('NOTIF-') && !screen.includes('INITIAL_NOTIFICATIONS'));
    const [english, marathi] = ['en', 'mr'].map((name) => {
      const block = screen.slice(screen.indexOf(`  ${name}: {`), screen.indexOf('\n  },', screen.indexOf(`  ${name}: {`)));
      return [...block.matchAll(/(?:^|, |\n    )(\w+): '/g)].map((match) => match[1]);
    });
    assert.ok(english.length > 20);
    assert.deepEqual(marathi, english);
    for (const state of ['text.off', 'text.none', 'text.unavailable', 'text.critical', 'REFRESH_MS']) assert.ok(screen.includes(state), state);
  });

  it('words the count and time for each language and ignores a late response', () => {
    const screen = read('components/portal/NotificationsScreen.tsx');
    for (const part of [
      'The count includes unverified news.', 'पडताळणी न झालेल्या बातम्यांचाही समावेश', "since: '{time} पासून'", 'if (tab.current !== showEnded) return;',
    ]) assert.ok(screen.includes(part), part);
  });

  it('drops sample tickets from the crisis queue when there are real ones, and labels them otherwise', () => {
    const queue = read('components/zones/EmergencyAlert/EmergencyAlert.tsx');
    assert.ok(queue.includes('realIncidents.length ? realIncidents : allIncidents'));
    assert.ok(queue.includes('{isSample && <SampleDataBadge />}'));
  });
});
