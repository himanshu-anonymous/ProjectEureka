import test from 'node:test';
import assert from 'node:assert/strict';
import { axisMax, chartRows, heatLevel, mapEntries, shapeId, toCsv } from '../src/lib/copilotCharts.ts';
import { DISTRICT_GEOMETRY } from '../src/data/maharashtraGeo.generated.ts';
import { MAHARASHTRA_36_DISTRICTS } from '../src/lib/liveEndpoints.ts';

test('every district code is drawn on its own shape', () => {
  const names = new Map(DISTRICT_GEOMETRY.map((shape) => [shape.id, shape.name]));
  for (const { code, name } of MAHARASHTRA_36_DISTRICTS) assert.equal(names.get(shapeId(code)), name, code);
  assert.equal(new Set(MAHARASHTRA_36_DISTRICTS.map(({ code }) => shapeId(code))).size, 36);
});

test('a district left out of the data has no value on the map', () => {
  const places = mapEntries([{ district_code: 'MH-07', name: 'Pune', value: 3 }]);
  assert.equal(places.get('pune').value, 3);
  assert.equal(places.get('nagpur'), undefined);
});

test('shades separate none, few and most', () => {
  assert.deepEqual([0, 1, 50, 1000].map((value) => heatLevel(value, 1000, 5)), [0, 1, 2, 5]);
});

test('counts are never cut off by a 100-point axis', () => {
  assert.equal(axisMax([120, 130], 'Releases'), undefined);
  assert.equal(axisMax([61], 'score'), 100);
});

test('charts can be switched from either data layout', () => {
  assert.deepEqual(chartRows({ categories: ['A'], values: [2] }).rows, [{ name: 'A', value: 2 }]);
  assert.deepEqual(chartRows({ x_key: 'day', y_key: 'n', data: [{ day: 1, n: 2 }] }).yKey, 'n');
});

test('downloads quote text and defuse formulas', () => {
  assert.equal(toCsv(['a', 'b'], [{ a: 'x,"y"', b: '=1+1' }, { a: -2, b: null }]), '\uFEFFa,b\r\n"x,""y""",\'=1+1\r\n-2,');
});
