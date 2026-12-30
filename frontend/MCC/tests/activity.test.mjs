import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { activityShade, headlinesFor, rankByActivity } from '../src/lib/activity.ts';

const row = (district_code, name, releases, news) => ({ district_code, name, releases, news, negative: 0, positive: 0 });

describe('dashboard activity', () => {
  it('ranks districts by real records and keeps to the chosen division', () => {
    const rows = [row('MH-03', 'Palghar', 1, 2), row('MH-07', 'Pune', 5, 5), row('MH-04', 'Thane', 0, 4)];
    assert.deepEqual(rankByActivity(rows).map((item) => item.name), ['Pune', 'Thane', 'Palghar']);
    assert.deepEqual(rankByActivity(rows, 'Konkan').map((item) => item.name), ['Thane', 'Palghar']);
  });

  it('shades a district without records grey, never as a low count', () => {
    assert.notEqual(activityShade(0, 100), activityShade(1, 100));
    assert.equal(activityShade(0, 0), activityShade(0, 100));
    assert.equal(activityShade(100, 100), '#1E3A8A');
    assert.notEqual(activityShade(3, 145), activityShade(29, 145));
  });

  it('puts headlines for the selected district first and keeps the rest', () => {
    const headline = (title, district_code) => ({ title, district_code });
    const all = [headline('state', null), headline('sambhajinagar', 'MH-17'), headline('pune', 'MH-07')];
    assert.deepEqual(headlinesFor(all, 'chhatrapati-sambhajinagar').map((item) => item.title), ['sambhajinagar', 'state', 'pune']);
    assert.deepEqual(headlinesFor(all, 'all'), all);
  });
});
