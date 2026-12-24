import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT_DIR = process.cwd();
const SRC_DIR = path.join(ROOT_DIR, 'src');

function collectFiles(dir, exts) {
  const results = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectFiles(full, exts));
    } else if (exts.some((ext) => entry.name.endsWith(ext))) {
      results.push(full);
    }
  }
  return results;
}

describe('Frontend Refinement Architecture, Smoke & State Contract Suite', () => {
  it('enforces zero direct fetch() calls outside src/api/ and server handlers', () => {
    const files = collectFiles(SRC_DIR, ['.ts', '.tsx', '.js', '.jsx']);
    const allowedPrefixes = [
      'app/api/',
      'api/client.ts',
      'lib/backendClient.ts',
      'lib/backendAuth.ts',
      'lib/districtSectionClient.ts',
    ];
    const violations = [];

    for (const file of files) {
      const rel = path.relative(SRC_DIR, file).replace(/\\/g, '/');
      if (allowedPrefixes.some((p) => rel.startsWith(p))) continue;
      const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
      lines.forEach((line, idx) => {
        if (/\bfetch\s*\(/.test(line)) {
          violations.push(`${rel}:${idx + 1}: ${line.trim()}`);
        }
      });
    }

    assert.deepEqual(violations, [], `Unexpected direct fetch() calls:\n${violations.join('\n')}`);
  });

  it('prevents client source detail page from importing server-only backendClient', () => {
    const src = fs.readFileSync(
      path.join(SRC_DIR, 'app', 'sources', '[type]', '[id]', 'page.tsx'),
      'utf8'
    );
    assert.ok(!src.includes("from '@/lib/backendClient'"), 'Client page must not import backendClient');
    assert.ok(src.includes("from '@/api/endpoints'"), 'Client page must use centralized API client');
    assert.ok(src.includes('Retry'), 'Source detail error state must expose a retry button');
  });

  it('verifies design tokens, shared UI primitives, and DataStateView states exist', () => {
    const tokens = fs.readFileSync(path.join(SRC_DIR, 'styles', 'tokens.css'), 'utf8');
    assert.ok(tokens.includes('--gov-primary:'));
    assert.ok(tokens.includes('--focus-ring:'));
    assert.ok(tokens.includes('--shadow-card:'));
    assert.ok(tokens.includes('--radius-xl:'));

    for (const uiFile of ['Button.tsx', 'Card.tsx', 'Badge.tsx', 'Table.tsx', 'DataStateView.tsx', 'ChartContainer.tsx']) {
      assert.ok(fs.existsSync(path.join(SRC_DIR, 'components', 'ui', uiFile)), `Missing shared UI component ${uiFile}`);
    }

    const dsv = fs.readFileSync(path.join(SRC_DIR, 'components', 'ui', 'DataStateView.tsx'), 'utf8');
    assert.ok(dsv.includes('role="status"'), 'Loading state must expose role="status"');
    assert.ok(dsv.includes('role="alert"'), 'Error state must expose role="alert"');
    assert.ok(dsv.includes('onRetry'), 'Error/empty states must support retry handler');
  });

  it('verifies main pages and refactored panels handle loading, error, empty, and accessibility invariants', () => {
    const layoutSrc = fs.readFileSync(path.join(SRC_DIR, 'app', 'layout.tsx'), 'utf8');
    assert.ok(!layoutSrc.includes('maximumScale: 1'), 'Viewport must allow pinch-to-zoom (WCAG 1.4.4)');

    const globalsSrc = fs.readFileSync(path.join(SRC_DIR, 'app', 'globals.css'), 'utf8');
    assert.ok(globalsSrc.includes(':focus-visible'), 'Global stylesheet must style keyboard focus-visible ring');

    for (const route of [
      'page.tsx',
      'dashboard/page.tsx',
      'districts/page.tsx',
      'crisis/page.tsx',
      'command-center/page.tsx',
      'konkan-index/page.tsx',
      'profile/page.tsx',
      'login/page.tsx',
    ]) {
      assert.ok(fs.existsSync(path.join(SRC_DIR, 'app', route)), `Main page route missing: ${route}`);
    }

    for (const panel of [
      'components/crisis/ActiveAlertsPanel.tsx',
      'components/crisis/RebuttalFeedbackWidget.tsx',
      'components/predictive/StgnnRiskForecastPanel.tsx',
      'features/konkan-index/PointsLostBreakdown.tsx',
    ]) {
      const content = fs.readFileSync(path.join(SRC_DIR, panel), 'utf8');
      assert.ok(content.includes('DataStateView'), `${panel} must render DataStateView for all async states`);
      assert.ok(content.includes('onRetry'), `${panel} must provide retry action`);
    }

    for (const chart of [
      'components/dashboard/DivisionBenchmarkChart.tsx',
      'components/dashboard/DepartmentResolutionChart.tsx',
      'components/dashboard/CitizenGrievanceVelocityChart.tsx',
      'components/dashboard/SentimentAssessmentChart.tsx',
      'components/zones/DistrictLeaderboard/DistrictPerformanceChart.tsx',
    ]) {
      const content = fs.readFileSync(path.join(SRC_DIR, chart), 'utf8');
      assert.ok(content.includes('ChartContainer'), `${chart} must use shared ChartContainer`);
    }
  });
});
