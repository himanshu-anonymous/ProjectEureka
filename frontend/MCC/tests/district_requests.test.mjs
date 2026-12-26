import { it } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import * as endpoints from '../src/lib/liveEndpoints.ts';

const require = createRequire(import.meta.url);
const ts = require('typescript');
const { createRoot } = require('react-dom/client');
const React = createRequire(require.resolve('react-dom/client'))('react');
const { act } = React;

// Exercise the actual panel handlers and hook effects. No host elements are mounted.
function load(file, imports) {
  const source = readFileSync(new URL('../src/' + file, import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, {
    fileName: file,
    compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.React, esModuleInterop: true,
    },
  });
  const exports = {};
  const ui = new Proxy({}, { get: (_, name) => name });
  new Function('require', 'exports', outputText)(
    (id) => id === 'react' ? React : imports[id] ?? ui, exports
  );
  return exports;
}

function mount(t, folder, name, api) {
  const store = { userRole: 'dg_admin', selectedDistrictId: 'thane', language: 'en' };
  const imports = {
    '@/stores/dashboardStore': { useDashboardStore: () => store },
    '@/lib/liveEndpoints': { ...endpoints, ...api },
  };
  imports['@/hooks/useDistrictScope'] = load('hooks/useDistrictScope.ts', imports);
  imports['@/hooks/useAsyncData'] = load('hooks/useAsyncData.ts', imports);
  const Panel = load('components/' + folder + '/' + name + '.tsx', imports)[name];

  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const document = { nodeType: 9, addEventListener() {} };
  globalThis.window = { document, HTMLIFrameElement: class {} };
  const root = createRoot({ nodeType: 1, tagName: 'DIV', ownerDocument: document, addEventListener() {} });
  t.after(async () => {
    await act(async () => root.unmount());
    delete globalThis.window;
    delete globalThis.IS_REACT_ACT_ENVIRONMENT;
  });

  let tree;
  function Capture() {
    const panel = Panel({});
    React.useLayoutEffect(() => { tree = panel; });
    return null;
  }
  function* elements(node) {
    if (Array.isArray(node)) {
      for (const child of node) yield* elements(child);
    } else if (React.isValidElement(node)) {
      yield node.props;
      yield* elements(node.props.actions);
      yield* elements(node.props.children);
    }
  }
  return {
    render: (changes = {}) => act(async () => {
      Object.assign(store, changes);
      root.render(React.createElement(Capture));
    }),
    find: (predicate) => [...elements(tree)].find(predicate),
    text: () => [...elements(tree)].flatMap(p => p.children).filter(v =>
      typeof v === 'number' || typeof v === 'string').join(' '),
  };
}

for (const [panel, method, label] of [
  ['ActiveAlertsPanel', 'fetchActiveAlerts', 'Critical'],
  ['RebuttalFeedbackWidget', 'fetchRebuttalFeedbackLoop', 'Improved'],
]) {
  it(panel + ' clears totals and pagination across scope changes, errors and outages', async (t) => {
    const requests = [];
    const view = mount(t, 'crisis', panel, {
      [method]: (params, _, signal) => new Promise(resolve => requests.push({ params, signal, resolve })),
    });
    const data = { items: [], total: 91, page: 1, has_next: true, critical_count: 37, summary: { improved: 37 } };
    await view.render();
    assert.deepEqual(requests.map(r => r.params.district_code), ['MH-04']);
    await act(async () => requests[0].resolve({ ok: true, data }));
    assert.ok(view.text().includes(label));
    assert.match(view.text(), /37.*91/);

    await act(async () => view.find(p => p['aria-label']?.startsWith('Next ')).onClick());
    assert.equal(requests[1].params.page, 2);
    assert.doesNotMatch(view.text(), /37|91/);
    await view.render({ selectedDistrictId: 'all' });
    assert.equal(requests[1].signal.aborted, true);
    assert.equal(requests[2].params.district_code, undefined);
    assert.equal(requests[2].params.page, 1);
    await act(async () => requests[2].resolve({ ok: false, error: 'denied' }));
    await act(async () => requests[1].resolve({ ok: true, data }));
    assert.equal(view.find(p => p.onRetry).error, 'denied');
    assert.ok(!view.text().includes(label));
    assert.doesNotMatch(view.text(), /37|91/);

    await view.render({ userRole: 'collector', currentUser: { district: 'Palghar' } });
    assert.equal(requests[3].params.district_code, 'MH-03');
    await act(async () => requests[3].resolve({
      ok: true, data: { ...data, source_status: 'unavailable', message: 'offline' },
    }));
    assert.match(view.text(), /offline/);
    assert.doesNotMatch(view.text(), /37|91/);

    await act(async () => view.find(p => p.children === 'Refresh').onClick());
    await act(async () => requests[4].resolve({ ok: true, data }));
    assert.match(view.text(), /37.*91/);
    await view.render({ currentUser: { district: 'Thane' } });
    assert.equal(requests[5].params.district_code, 'MH-04');
    assert.doesNotMatch(view.text(), /37|91/);
    await act(async () => requests[5].resolve({ ok: false, error: 'unreachable' }));
    assert.equal(view.find(p => p.onRetry).error, 'unreachable');
    assert.doesNotMatch(view.text(), /37|91/);
  });
}

it('only probe clicks use Copilot, even after selection changes, refresh, retry and scope changes', async (t) => {
  const calls = [];
  const view = mount(t, 'predictive', 'StgnnRiskForecastPanel', {
    fetchStgnnRiskForecast: async params => {
      calls.push(params);
      if (calls.length === 4) return { ok: false, error: 'probe failed' };
      return { ok: true, data: { rsi_gap: 'missing', district_risk_matrix: [] } };
    },
  });
  const probe = () => act(async () => view.find(p => p.children?.startsWith?.('Probe Single')).onClick());
  await view.render();
  await probe();
  await act(async () => view.find(p => p['aria-label']?.startsWith('Select district')).onChange({
    target: { value: 'MH-04' },
  }));
  assert.equal(calls.length, 2);
  await act(async () => view.find(p => p.children === 'Refresh').onClick());
  await probe();
  await act(async () => view.find(p => p.onRetry).onRetry());
  await view.render({ userRole: 'collector', currentUser: { district: 'Palghar' } });
  await probe();
  assert.deepEqual(calls, [
    {}, { probe_copilot: 1, district_code: 'MH-01' },
    {}, { probe_copilot: 1, district_code: 'MH-04' },
    {}, { district_code: 'MH-03' }, { probe_copilot: 1, district_code: 'MH-03' },
  ]);
});

it('print clipping outlasts the proxy deadline and neither OCR nor a probe retries a 503', async (t) => {
  const route = readFileSync(new URL('../src/app/api/v1/ingestion/print-clipping/route.ts', import.meta.url), 'utf8');
  const proxyTimeout = Number(route.match(/timeoutMs:\s*([\d_]+)/)[1].replaceAll('_', ''));
  const timers = t.mock.method(globalThis, 'setTimeout');
  const fetch = t.mock.method(globalThis, 'fetch', async () => new Response('{}', { status: 503 }));
  const result = await endpoints.submitPrintClipping({ headline: 'test' });
  assert.equal(result.status, 503);
  assert.ok(timers.mock.calls[0].arguments[1] > proxyTimeout);
  assert.equal(fetch.mock.callCount(), 1);
  await endpoints.fetchStgnnRiskForecast({ district_code: 'MH-04', probe_copilot: 1 });
  assert.equal(fetch.mock.callCount(), 2);
});
