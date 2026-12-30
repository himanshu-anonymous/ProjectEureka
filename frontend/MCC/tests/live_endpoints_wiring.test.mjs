import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  MAHARASHTRA_36_DISTRICTS,
  MAX_PRINT_CLIPPING_BYTES,
  fetchActiveAlerts,
  fetchRebuttalFeedbackLoop,
  fetchStgnnRiskForecast,
  filterStgnnMatrixByScope,
  formatPrintOcrOutcomeNotice,
  resolveDistrictCode,
  resolveUserDistrictScope,
  submitPrintClipping,
  validateAndBuildPrintClippingPayload,
} from '../src/lib/liveEndpoints.ts';

const ROOT_DIR = process.cwd();

describe('Live FastAPI Governance Endpoints & RBAC UI Wiring', () => {
  describe('1. RBAC District Scoping & Catalog Resolution', () => {
    it('resolves district aliases and 36 canonical Maharashtra district codes', () => {
      assert.equal(MAHARASHTRA_36_DISTRICTS.length, 36);
      assert.equal(resolveDistrictCode('Palghar'), 'MH-03');
      assert.equal(resolveDistrictCode('thane'), 'MH-04');
      assert.equal(resolveDistrictCode('Aurangabad'), 'MH-17');
      assert.equal(resolveDistrictCode('Ahmednagar'), 'MH-25');
      assert.equal(resolveDistrictCode('mh-31'), 'MH-31');
      assert.equal(resolveDistrictCode('All'), null);
    });

    it('enforces role-based district scopes for DG Admin, Division Head, Collector, and DIO Desk', () => {
      const adminScope = resolveUserDistrictScope('dg_admin', 'All Maharashtra', 'All');
      assert.equal(adminScope.scopeType, 'all');
      assert.equal(adminScope.permittedDistricts.length, 36);
      assert.equal(adminScope.permittedCodes, null);
      assert.equal(adminScope.lockedDistrictCode, null);

      const konkanScope = resolveUserDistrictScope('director_konkan', 'Konkan', 'Active Districts');
      assert.equal(konkanScope.scopeType, 'division');
      assert.equal(konkanScope.division, 'Konkan');
      assert.ok(konkanScope.permittedCodes?.has('MH-03'));
      assert.ok(konkanScope.permittedCodes?.has('MH-04'));
      assert.ok(!konkanScope.permittedCodes?.has('MH-07')); // Pune excluded

      const collectorScope = resolveUserDistrictScope('collector', 'Konkan', 'Palghar');
      assert.equal(collectorScope.scopeType, 'district');
      assert.equal(collectorScope.lockedDistrictCode, 'MH-03');
      assert.deepEqual([...(collectorScope.permittedCodes || [])], ['MH-03']);

      const dioScope = resolveUserDistrictScope('dio_desk', 'Konkan', 'Thane');
      assert.equal(dioScope.scopeType, 'district');
      assert.equal(dioScope.lockedDistrictCode, 'MH-04');
    });

    it('filters STGNN 36-district forecast matrix by RBAC scope', () => {
      const fullMatrix = MAHARASHTRA_36_DISTRICTS.map((d, i) => ({
        district_id: i + 1,
        district_code: d.code,
        district_name: d.name,
        division: d.division,
        risk_score: d.code === 'MH-04' ? 0.82 : 0.25,
        risk_level: d.code === 'MH-04' ? 'CRITICAL' : 'MEDIUM',
        forecasted_volume_6h: 12,
        forecasted_rumors_6h: 2,
      }));

      const collectorScope = resolveUserDistrictScope('collector', 'Konkan', 'Thane');
      const filteredCollector = filterStgnnMatrixByScope(fullMatrix, collectorScope);
      assert.equal(filteredCollector.length, 1);
      assert.equal(filteredCollector[0].district_code, 'MH-04');

      const konkanScope = resolveUserDistrictScope('director_konkan', 'Konkan', 'All');
      const filteredKonkan = filterStgnnMatrixByScope(fullMatrix, konkanScope);
      assert.equal(filteredKonkan.length, 7);
      assert.ok(filteredKonkan.every((item) => item.division === 'Konkan'));
    });
  });

  describe('2. Print Clipping Payload Validation & OCR Degradation Handling', () => {
    it('validates MIME types, size ceiling, http(s) URL, and required fields', () => {
      const emptyRes = validateAndBuildPrintClippingPayload({ outlet: 'Loksatta' });
      assert.equal(emptyRes.ok, false);

      const badUrl = validateAndBuildPrintClippingPayload({
        headline: 'Test headline',
        source_url: 'javascript:alert(1)',
      });
      assert.equal(badUrl.ok, false);

      const badMime = validateAndBuildPrintClippingPayload({
        image_base64: 'YWJj',
        mime_type: 'application/pdf',
      });
      assert.equal(badMime.ok, false);

      const tooLarge = validateAndBuildPrintClippingPayload({
        image_base64: 'YWJj',
        mime_type: 'image/png',
        imageByteLength: MAX_PRINT_CLIPPING_BYTES + 1,
      });
      assert.equal(tooLarge.ok, false);

      const valid = validateAndBuildPrintClippingPayload({
        headline: 'Palghar Water Supply Update',
        outlet: 'Loksatta',
        district_code: 'Palghar',
        image_base64: 'data:image/png;base64,iVBORw0KGgo=',
        mime_type: 'image/png',
        languages: 'mar+hin+eng',
        imageByteLength: 1024,
      });
      assert.equal(valid.ok, true);
      if (valid.ok) {
        assert.equal(valid.payload.district_code, 'MH-03');
        assert.equal(valid.payload.mime_type, 'image/png');
        assert.equal(valid.payload.languages, 'mar+hin+eng');
      }
    });

    it('formats graceful fallback notices when Tesseract OCR is unavailable or empty', () => {
      const degradedNotice = formatPrintOcrOutcomeNotice({
        status: 'ingested',
        clipping_id: 'CLP-ABC123',
        raw_event_id: 'evt-1',
        district_code: 'MH-03',
        district_codes: ['MH-03'],
        language: 'mr',
        provenance: 'print_clipping_degraded',
        ocr: {
          available: false,
          status: 'unavailable',
          detail: 'tesseract binary not found; OCR skipped cleanly.',
        },
        dispatched: true,
      });
      assert.equal(degradedNotice.tone, 'warning');
      assert.ok(degradedNotice.message.includes('CLP-ABC123'));
      assert.ok(degradedNotice.message.includes('tesseract binary not found'));

      const okNotice = formatPrintOcrOutcomeNotice({
        status: 'ingested',
        clipping_id: 'CLP-XYZ789',
        raw_event_id: 'evt-2',
        district_code: 'MH-04',
        district_codes: ['MH-04'],
        language: 'mr',
        provenance: 'print_ocr',
        ocr: { available: true, status: 'ok', detail: null },
        dispatched: true,
      });
      assert.equal(okNotice.tone, 'success');
      assert.ok(okNotice.message.includes('CLP-XYZ789'));
    });
  });

  describe('3. Client Fetch Helpers (Mocked Fetch Contract Verification)', () => {
    it('queries /api/v1/alerts/active and handles 403 RBAC rejections', async () => {
      const origFetch = globalThis.fetch;
      const calls = [];
      globalThis.fetch = async (input, init) => {
        calls.push({ url: String(input), init });
        return new Response(
          JSON.stringify({
            total: 1,
            page: 1,
            page_size: 6,
            has_next: false,
            critical_count: 1,
            high_count: 0,
            items: [
              {
                alert_id: 'ALT-1',
                rule_id: 'rumor_sla_breach_risk',
                severity: 'critical',
                district_code: 'MH-03',
                district_name: 'Palghar',
                title: 'Palghar: 90m SLA BREACHED',
                metric_value: 95.5,
                threshold: 70,
                sla_breached: true,
                triggered_at: '2026-12-21T18:00:00Z',
                related_ids: ['T-1'],
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      };

      try {
        const okRes = await fetchActiveAlerts({ district_code: 'MH-03', page: 1, page_size: 6 }, 'tok-123');
        assert.equal(okRes.ok, true);
        assert.equal(okRes.data?.items[0].district_code, 'MH-03');
        assert.equal(calls[0].url, '/api/v1/alerts/active?district_code=MH-03&page=1&page_size=6');
        assert.equal(calls[0].init?.credentials, 'same-origin');
        assert.equal(calls[0].init?.headers?.Authorization, 'Bearer tok-123');

        globalThis.fetch = async () =>
          new Response(JSON.stringify({ detail: 'Forbidden district' }), { status: 403 });
        const forbiddenRes = await fetchActiveAlerts({ district_code: 'MH-07' }, 'tok-123');
        assert.equal(forbiddenRes.ok, false);
        assert.equal(forbiddenRes.status, 403);
        assert.equal(forbiddenRes.error, 'Forbidden district');
      } finally {
        globalThis.fetch = origFetch;
      }
    });

    it('queries /api/v1/hermes/feedback-loop, /api/v1/ingestion/print-clipping, and /api/v1/predictive/stgnn', async () => {
      const origFetch = globalThis.fetch;
      const seen = [];

      globalThis.fetch = async (input, init) => {
        const url = String(input);
        seen.push(`${init?.method || 'GET'} ${url}`);
        if (url.startsWith('/api/v1/hermes/feedback-loop')) {
          return new Response(
            JSON.stringify({
              total: 1,
              page: 1,
              page_size: 5,
              has_next: false,
              summary: { improved: 1, stable: 0, deteriorated: 0, insufficient_data: 0 },
              items: [],
            }),
            { status: 200 }
          );
        }
        if (url.startsWith('/api/v1/ingestion/print-clipping')) {
          return new Response(
            JSON.stringify({
              status: 'ingested',
              clipping_id: 'CLP-100',
              raw_event_id: 'uuid-1',
              district_code: 'MH-03',
              district_codes: ['MH-03'],
              language: 'mr',
              provenance: 'print_ocr',
              ocr: { available: true, status: 'ok', detail: null },
              dispatched: true,
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            forecast_timestamp: '2026-12-21T18:00:00Z',
            forecast_horizon_hours: 6,
            total_districts_monitored: 36,
            provenance: 'local_onnx',
            source_status: 'live',
            district_risk_matrix: [],
          }),
          { status: 200 }
        );
      };

      try {
        const fb = await fetchRebuttalFeedbackLoop({ page: 1, page_size: 5 }, 'tok');
        assert.equal(fb.ok, true);
        assert.equal(fb.data?.summary.improved, 1);

        const clip = await submitPrintClipping(
          { outlet: 'Sakal', district_code: 'MH-03', headline: 'Test', mime_type: 'image/png', languages: 'mar+hin+eng' },
          'tok'
        );
        assert.equal(clip.ok, true);
        assert.equal(clip.data?.clipping_id, 'CLP-100');

        const stgnn = await fetchStgnnRiskForecast({}, 'tok');
        assert.equal(stgnn.ok, true);
        assert.equal(stgnn.data?.provenance, 'local_onnx');

        assert.deepEqual(seen, [
          'GET /api/v1/hermes/feedback-loop?page=1&page_size=5',
          'POST /api/v1/ingestion/print-clipping',
          'GET /api/v1/predictive/stgnn',
        ]);
      } finally {
        globalThis.fetch = origFetch;
      }
    });
  });

  describe('4. Next.js Proxy Routes & MCC Component Wiring Verification', () => {
    it('verifies all four Next.js API proxy routes enforce resolveFastApiAuth and backend contracts', () => {
      const routes = [
        'src/app/api/v1/alerts/active/route.ts',
        'src/app/api/v1/hermes/feedback-loop/route.ts',
        'src/app/api/v1/ingestion/print-clipping/route.ts',
        'src/app/api/v1/predictive/stgnn/route.ts',
      ];
      for (const rel of routes) {
        const full = path.join(ROOT_DIR, rel);
        assert.ok(fs.existsSync(full), `Missing proxy route ${rel}`);
        const src = fs.readFileSync(full, 'utf8');
        assert.ok(src.includes('resolveFastApiAuth'), `${rel} must call resolveFastApiAuth`);
        assert.ok(src.includes('status: 401'), `${rel} must reject unauthenticated requests with 401`);
      }

      const printProxy = fs.readFileSync(
        path.join(ROOT_DIR, 'src/app/api/v1/ingestion/print-clipping/route.ts'),
        'utf8'
      );
      assert.ok(printProxy.includes('multipart/form-data'), 'Print proxy must bridge multipart/form-data to FastAPI JSON');
      assert.ok(printProxy.includes('/api/v1/ingestion/print-clipping'), 'Print proxy must target FastAPI print-clipping endpoint');
    });

    it('verifies all four UI components are mounted across Crisis, Dashboard, OCRFeed, Newspaper, and RawIngestion', () => {
      const components = [
        'src/components/crisis/ActiveAlertsPanel.tsx',
        'src/components/crisis/RebuttalFeedbackWidget.tsx',
        'src/components/ingestion/PrintClippingIntakeModal.tsx',
        'src/components/predictive/StgnnRiskForecastPanel.tsx',
      ];
      for (const rel of components) {
        assert.ok(fs.existsSync(path.join(ROOT_DIR, rel)), `Missing component ${rel}`);
      }

      const crisisSrc = fs.readFileSync(path.join(ROOT_DIR, 'src/components/portal/CrisisScreen.tsx'), 'utf8');
      assert.ok(crisisSrc.includes('<ActiveAlertsPanel'), 'CrisisScreen must render ActiveAlertsPanel');
      assert.ok(crisisSrc.includes('<RebuttalFeedbackWidget'), 'CrisisScreen must render RebuttalFeedbackWidget');
      assert.ok(crisisSrc.includes('<StgnnRiskForecastPanel'), 'CrisisScreen must render StgnnRiskForecastPanel');

      const dashSrc = fs.readFileSync(
        path.join(ROOT_DIR, 'src/components/dashboard/ThreeColumnDashboard.tsx'),
        'utf8'
      );
      assert.ok(dashSrc.includes('<ActiveAlertsPanel'), 'ThreeColumnDashboard crisis view must render ActiveAlertsPanel');
      assert.ok(dashSrc.includes('<StgnnRiskForecastPanel'), 'ThreeColumnDashboard crisis view must render StgnnRiskForecastPanel');

      const ocrSrc = fs.readFileSync(path.join(ROOT_DIR, 'src/components/zones/OCRFeed/OCRFeed.tsx'), 'utf8');
      assert.ok(ocrSrc.includes('<PrintClippingIntakeModal'), 'OCRFeed must mount PrintClippingIntakeModal');

      const newsSrc = fs.readFileSync(path.join(ROOT_DIR, 'src/components/portal/NewspaperScreen.tsx'), 'utf8');
      assert.ok(newsSrc.includes('<PrintClippingIntakeModal'), 'NewspaperScreen must mount PrintClippingIntakeModal');

      const rawSrc = fs.readFileSync(
        path.join(ROOT_DIR, 'src/components/commandCenter/RawIngestionView.tsx'),
        'utf8'
      );
      assert.ok(rawSrc.includes('<PrintClippingIntakeModal'), 'RawIngestionView must mount PrintClippingIntakeModal');
    });
  });
});
