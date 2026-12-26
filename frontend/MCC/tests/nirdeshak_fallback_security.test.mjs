import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT_DIR = process.cwd();

describe('DGIPR Nirdeshak Fallback Reporting, Feature Flag, Auth SSE & RBAC Suite', () => {
  const copilotRoutePath = path.join(ROOT_DIR, 'src', 'app', 'api', 'v1', 'copilot', '[...path]', 'route.ts');
  const copilotDrawerPath = path.join(ROOT_DIR, 'src', 'components', 'copilot', 'CopilotDrawer.tsx');
  const headerPath = path.join(ROOT_DIR, 'src', 'components', 'layout', 'Header.tsx');
  const layoutPath = path.join(ROOT_DIR, 'src', 'components', 'layout', 'DashboardLayout.tsx');
  const toolbarPath = path.join(ROOT_DIR, 'src', 'components', 'layout', 'DashboardToolbar.tsx');

  it('1. Copilot proxy outage fallback explicitly reports fallback=true and non-live source_status', () => {
    const routeSrc = fs.readFileSync(copilotRoutePath, 'utf8');
    const catchAltIdx = routeSrc.indexOf('const synthesized = synthesizeCopilotQuery(userQuery, currentOfficer)');
    assert.ok(catchAltIdx !== -1, 'Offline fallback branch must call synthesizeCopilotQuery with officer context');

    const endRespIdx = routeSrc.indexOf('return new Response(stream', catchAltIdx);
    assert.ok(endRespIdx !== -1, 'Offline fallback branch must return SSE Response stream');
    const fallbackSlice = routeSrc.slice(catchAltIdx, endRespIdx);
    assert.ok(fallbackSlice.includes("source_status: 'demo'"), 'Fallback done payload must set source_status to demo');
    assert.ok(fallbackSlice.includes('fallback: true'), 'Fallback done payload must set fallback: true');
    assert.ok(!fallbackSlice.includes("source_status: 'live'"), 'Fallback done payload must NEVER claim source_status: live');
    assert.ok(!fallbackSlice.includes('fallback: false'), 'Fallback done payload must NEVER claim fallback: false');
    assert.ok(fallbackSlice.includes('evidence_pack: synthesized.evidence_pack'), 'Fallback done payload must preserve evidence_pack');
    assert.ok(fallbackSlice.includes('claims: synthesized.claims'), 'Fallback done payload must preserve claims');
  });

  it('2. CopilotDrawer renders explicit fallback warning alert, provenance citations, and docked HUD trigger', () => {
    const drawerSrc = fs.readFileSync(copilotDrawerPath, 'utf8');
    assert.ok(
      drawerSrc.includes("msg.fallback || (msg.sourceStatus && msg.sourceStatus !== 'live')"),
      'CopilotDrawer must gate fallback banner on msg.fallback or non-live sourceStatus'
    );
    assert.ok(
      drawerSrc.includes('role="alert"') && drawerSrc.includes('fallback/demo data'),
      'CopilotDrawer must render accessible role="alert" banner warning about fallback/demo data'
    );
    assert.ok(drawerSrc.includes('handleEvidenceClick'), 'CopilotDrawer must preserve [E*] citation click inspection');
    assert.ok(drawerSrc.includes('sourceUrl: evItem?.source_url'), 'CopilotDrawer must preserve provenance sourceUrl inspection');
    assert.ok(drawerSrc.includes('fixed right-0 top-1/2 -translate-y-1/2'), 'CopilotDrawer must use docked edge HUD trigger');
  });

  it('keeps the 403 notice specific to a forbidden proxy response', () => {
    const drawer = fs.readFileSync(copilotDrawerPath, 'utf8');
    const route = fs.readFileSync(copilotRoutePath, 'utf8');
    assert.match(drawer, /msg\.sourceStatus === 'unavailable'\s*\? 'Live data is unavailable for this request\.'/);
    assert.doesNotMatch(drawer, /disabled or forbidden|HTTP 403/);
    assert.match(route, /status === 403[\s\S]*Copilot Disabled on Backend \(HTTP 403\)/);
  });

  it('3. Feature flag NEXT_PUBLIC_COPILOT_ENABLED gates Header, Toolbar, and DashboardLayout drawer mounts', () => {
    const headerSrc = fs.readFileSync(headerPath, 'utf8');
    const layoutSrc = fs.readFileSync(layoutPath, 'utf8');
    const toolbarSrc = fs.readFileSync(toolbarPath, 'utf8');

    assert.ok(
      headerSrc.includes("NEXT_PUBLIC_COPILOT_ENABLED !== 'false'") && headerSrc.includes('Nirdeshak'),
      'Header must preserve Nirdeshak trigger gated behind NEXT_PUBLIC_COPILOT_ENABLED'
    );
    assert.ok(
      layoutSrc.includes("NEXT_PUBLIC_COPILOT_ENABLED !== 'false'") && layoutSrc.includes('<CopilotDrawer />'),
      'DashboardLayout must gate CopilotDrawer mount behind NEXT_PUBLIC_COPILOT_ENABLED'
    );
    assert.ok(
      toolbarSrc.includes("NEXT_PUBLIC_COPILOT_ENABLED !== 'false'") && toolbarSrc.includes('setCopilotOpen(true)'),
      'DashboardToolbar Nirdeshak button must be gated behind NEXT_PUBLIC_COPILOT_ENABLED'
    );
  });

  it('4. Authenticated SSE handling sends credentials and Bearer token, and route enforces RBAC scoping', () => {
    const drawerSrc = fs.readFileSync(copilotDrawerPath, 'utf8');
    const apiClientSrc = fs.readFileSync(path.join(ROOT_DIR, 'src', 'api', 'client.ts'), 'utf8');
    const apiEndpointsSrc = fs.readFileSync(path.join(ROOT_DIR, 'src', 'api', 'endpoints.ts'), 'utf8');
    const routeSrc = fs.readFileSync(copilotRoutePath, 'utf8');

    assert.ok(drawerSrc.includes('getEffectiveToken'), 'CopilotDrawer must resolve auth token consistently');
    assert.ok(drawerSrc.includes('openCopilotQueryStream'), 'CopilotDrawer must use centralized openCopilotQueryStream endpoint helper');
    assert.ok(apiEndpointsSrc.includes("'/api/v1/copilot/query'"), 'openCopilotQueryStream must target /api/v1/copilot/query');
    assert.ok(apiClientSrc.includes("credentials: options.credentials ?? 'same-origin'"), 'API client must send same-origin cookies by default');
    assert.ok(apiClientSrc.includes('`Bearer ${options.token}`'), 'API client must forward Bearer authorization header');
    assert.ok(routeSrc.includes('resolveOfficerAndToken'), 'Copilot proxy must resolve authenticated officer profile & backend JWT');
    assert.ok(routeSrc.includes("access_denied"), 'Copilot fallback synthesizer must enforce district/division RBAC boundaries');
    assert.ok(routeSrc.includes("isCollectorOrDio") && routeSrc.includes("isDivisionHead"), 'Copilot proxy must scope collector/DIO and division head access');
  });
});
