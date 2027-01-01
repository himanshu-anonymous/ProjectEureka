import { after, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

// Transpile Phase 5B pure TypeScript modules into an isolated temp directory using
// the repo's installed `typescript` devDependency so tests run cleanly on both
// Node 20+ CI and Node 26 without altering tsconfig.json or duplicating .js files.
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'eureka-np5b-test-'));
after(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

function transpile(fileName) {
  const srcPath = path.join(process.cwd(), 'src', 'lib', 'newspaper', fileName);
  const src = fs.readFileSync(srcPath, 'utf8');
  const out = ts.transpileModule(src, {
    fileName,
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
    },
  });
  const rewritten = out.outputText
    .replaceAll("from './config'", "from './config.mjs'")
    .replaceAll("from './types'", "from './types.mjs'")
    .replaceAll("from './client'", "from './client.mjs'");
  const target = path.join(tmpDir, fileName.replace(/\.ts$/, '.mjs'));
  fs.writeFileSync(target, rewritten, 'utf8');
  return pathToFileURL(target).href;
}

const typesMod = await import(transpile('types.ts'));
transpile('config.ts');
transpile('client.ts');
const sel = await import(transpile('selection.ts'));

const { NewspaperClientError } = typesMod;

const ED_LOK_MUM_13 = '11111111-1111-4111-8111-111111111113';
const ED_LOK_MUM_01 = '11111111-1111-4111-8111-111111111101';
const ED_LOK_PUN_13 = '22222222-2222-4222-8222-222222222213';
const ED_SAK_PUN_13 = '33333333-3333-4333-8333-333333333313';

function makePubs() {
  return [
    { code: 'lokmat', display_name: 'Lokmat', language: 'mr', is_active: true },
    { code: 'sakal', display_name: 'Sakal', language: 'mr', is_active: true },
    { code: 'unknown_daily', display_name: '', language: 'mr', is_active: true },
  ];
}

function makeEdition(id, pubCode, pubName, editionCode, publishDate, opts = {}) {
  return {
    edition_id: id,
    publication_code: pubCode,
    publication_name: pubName,
    edition_code: editionCode,
    publish_date: publishDate,
    source_type: 'DIRECT_UPLOAD',
    status: opts.status ?? 'COMPLETED',
    expected_page_count: opts.expectedPageCount ?? 12,
    regional_variant: opts.regionalVariant ?? null,
    supplement_label: opts.supplementLabel ?? null,
    completed_pages: opts.completedPages ?? 12,
    failed_pages: opts.failedPages ?? 0,
    pending_or_processing_pages: opts.pendingPages ?? 0,
    updated_at: '2026-12-20T10:00:00Z',
  };
}

function makePage(editionId, physicalNumber, opts = {}) {
  const hex = String(physicalNumber).padStart(12, '0');
  const edTag = editionId.slice(0, 8);
  return {
    page_id: opts.pageId ?? `${edTag}-0000-4000-8000-${hex}`,
    edition_id: editionId,
    physical_page_number: physicalNumber,
    printed_page_number: opts.printedPageNumber ?? null,
    supplement_label: opts.supplementLabel ?? null,
    is_double_page_spread: opts.isDoublePageSpread ?? null,
    status: opts.status ?? 'COMPLETED',
    image_available: opts.imageAvailable ?? true,
    image_sha256: opts.imageSha256 ?? (physicalNumber === 10 ? 'a'.repeat(64) : null),
    ocr_text_available: opts.ocrTextAvailable ?? true,
    extraction_method: opts.extractionMethod ?? 'PDF_TEXT',
    ocr_engine: opts.ocrEngine ?? 'pypdfium2',
    ocr_model_version: opts.ocrModelVersion ?? '5.15.2',
    is_mock: false,
    engine_confidence_score: null,
    accuracy_verified: false,
    attempt_count: 1,
    error_summary: opts.errorSummary ?? null,
  };
}

describe('Phase 5B L1 — Pure Formatting, Sorting, Region/Date Derivation & Error Mapping', () => {
  it('sorts physical pages numerically (1..12, never lexical 1, 10, 11, 2) and preserves optional metadata', () => {
    const shuffled = [
      makePage(ED_LOK_MUM_13, 10, { printedPageNumber: '8', supplementLabel: 'Main' }),
      makePage(ED_LOK_MUM_13, 2, { isDoublePageSpread: true }),
      makePage(ED_LOK_MUM_13, 12),
      makePage(ED_LOK_MUM_13, 1),
      makePage(ED_LOK_MUM_13, 11),
    ];
    const sorted = sel.sortPagesNumerically(shuffled);
    assert.deepEqual(
      sorted.map((p) => p.physical_page_number),
      [1, 2, 10, 11, 12]
    );
    assert.equal(sorted[0].printed_page_number, null);
    assert.equal(sorted[1].is_double_page_spread, true);
    assert.equal(sorted[2].printed_page_number, '8');
    assert.equal(sorted[2].supplement_label, 'Main');
  });

  it('formats YYYY-MM-DD calendar dates deterministically without timezone shifts', () => {
    assert.equal(sel.formatDisplayDate('2026-12-13', 'en'), '13 Dec 2026');
    assert.equal(sel.formatDisplayDate('2026-01-01', 'en'), '01 Jan 2026');
    assert.equal(sel.formatDisplayDate('2026-12-13', 'mr'), '13 डिसेंबर 2026');
    assert.equal(sel.formatDisplayDate(null, 'en'), '—');
    assert.equal(sel.getPublicationDisplayName(makePubs()[2]), 'unknown_daily');
  });

  it('derives regional editions and descending dates strictly from backend rows', () => {
    const editions = [
      makeEdition(ED_LOK_MUM_01, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-01'),
      makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13', { regionalVariant: 'Mumbai Main' }),
      makeEdition(ED_LOK_PUN_13, 'lokmat', 'Lokmat', 'pune', '2026-12-13'),
    ];
    const regions = sel.deriveRegionalEditions(editions);
    assert.deepEqual(
      regions.map((r) => ({ code: r.editionCode, label: r.label, count: r.editionCount, latest: r.latestPublishDate })),
      [
        { code: 'mumbai-city', label: 'Mumbai Main', count: 2, latest: '2026-12-13' },
        { code: 'pune', label: 'Pune', count: 1, latest: '2026-12-13' },
      ]
    );
    assert.deepEqual(sel.deriveDatesForRegion(editions, 'mumbai-city'), ['2026-12-13', '2026-12-01']);
    assert.equal(sel.resolveEditionForSelection(editions, 'mumbai-city', '2026-12-05'), null);
  });

  it('classifies proxy-disabled, backend-disabled, 401, 403, 502, 504, and abort cleanly', () => {
    const eProxy = sel.classifyNewspaperError(
      new NewspaperClientError({
        message: 'Newspaper frontend integration is disabled.',
        status: 503,
        errorCode: 'FEATURE_DISABLED',
      })
    );
    assert.equal(eProxy.kind, 'disabled_proxy');

    const eBackend = sel.classifyNewspaperError(
      new NewspaperClientError({
        message: 'Newspaper pipeline is disabled.',
        status: 503,
        errorCode: 'FEATURE_DISABLED',
      })
    );
    assert.equal(eBackend.kind, 'disabled_backend');

    assert.equal(
      sel.classifyNewspaperError(
        new NewspaperClientError({ message: 'Auth required', status: 401, errorCode: 'UNAUTHORIZED' })
      ).kind,
      'unauthenticated'
    );
    assert.equal(
      sel.classifyNewspaperError(
        new NewspaperClientError({ message: 'Forbidden', status: 403, errorCode: 'FORBIDDEN' })
      ).kind,
      'forbidden'
    );
    assert.equal(
      sel.classifyNewspaperError(
        new NewspaperClientError({ message: 'Down', status: 502, errorCode: 'UPSTREAM_UNAVAILABLE' })
      ).kind,
      'unavailable'
    );
    assert.equal(
      sel.classifyNewspaperError(
        new NewspaperClientError({ message: 'Timeout', status: 504, errorCode: 'UPSTREAM_TIMEOUT', isTimeout: true })
      ).kind,
      'timeout'
    );
    assert.equal(
      sel.classifyNewspaperError(
        new NewspaperClientError({ message: 'Cancelled', status: 0, errorCode: 'REQUEST_ABORTED', isAborted: true })
      ).kind,
      'aborted'
    );
  });
});

describe('Phase 5B L2 — Reducer Transitions, Page Navigation, Stale Response Guards & Pagination', () => {
  it('resolves publication -> region -> date -> 12-page edition -> page 10 UUID and clears on switch', () => {
    let s = sel.createInitialSelectionState();
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_START' });
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
    assert.equal(s.selectedPublicationCode, 'lokmat');

    const lokEditions = [
      makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13'),
      makeEdition(ED_LOK_MUM_01, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-01'),
      makeEdition(ED_LOK_PUN_13, 'lokmat', 'Lokmat', 'pune', '2026-12-13'),
    ];
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: lokEditions,
      truncated: false,
    });
    assert.equal(s.selectedEditionCode, 'mumbai-city');
    assert.equal(s.selectedPublishDate, '2026-12-13');
    assert.equal(s.activeEditionId, ED_LOK_MUM_13);

    // Load 12 shuffled pages with non-sequential custom ID for page 10.
    const page10Uuid = 'aaaaaaaa-bbbb-4ccc-8ddd-000000000010';
    const pages = [
      makePage(ED_LOK_MUM_13, 10, { pageId: page10Uuid, printedPageNumber: '10', status: 'FAILED', ocrTextAvailable: false }),
      ...Array.from({ length: 12 }, (_, idx) => idx + 1)
        .filter((n) => n !== 10)
        .map((n) => makePage(ED_LOK_MUM_13, n)),
    ];
    s = sel.newspaperSelectionReducer(s, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_LOK_MUM_13,
      detail: { edition: lokEditions[0], pages },
      processingStatus: {
        edition_id: ED_LOK_MUM_13,
        publication_code: 'lokmat',
        edition_code: 'mumbai-city',
        publish_date: '2026-12-13',
        edition_status: 'PARTIAL_FAILURE',
        expected_page_count: 12,
        completed_pages: 11,
        failed_pages: 1,
        retry_eligible_pages: 0,
        processing_pages: 0,
        pending_or_queued_pages: 0,
        images_ready_pages: 12,
        mock_pages: 0,
      },
    });
    assert.deepEqual(
      s.pages.map((p) => p.physical_page_number),
      [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
    );
    // Select FAILED page 10 — must remain selectable and expose real UUID + handoff.
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_PAGE', pageId: page10Uuid });
    const handoff = sel.buildPhase5CHandoff(s);
    assert.ok(handoff);
    assert.equal(handoff.selectedPageId, page10Uuid);
    assert.equal(handoff.physicalPageNumber, 10);
    assert.equal(handoff.imageAvailable, true);
    assert.equal(handoff.ocrTextAvailable, false);
    assert.equal(handoff.pageStatus, 'FAILED');
    assert.equal(handoff.editionStatus, 'PARTIAL_FAILURE');
    assert.equal(handoff.imagesReadyPages, 12);
    assert.equal(handoff.imageWidthPx, null);
    assert.equal(handoff.imageHeightPx, null);
    assert.equal(handoff.accuracyVerified, false);

    // Selecting empty/unavailable date preserves explicit date and clears stale edition/pages.
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_DATE', publishDate: '2026-11-15' });
    assert.equal(s.selectedPublishDate, '2026-11-15');
    assert.equal(s.dateExplicitlySelected, true);
    assert.equal(s.activeEditionId, null);
    assert.equal(s.pages.length, 0);
    assert.equal(s.selectedPageId, null);
    assert.equal(sel.buildPhase5CHandoff(s), null);

    // Switching publication clears incompatible region, date, edition, and page state.
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_PUBLICATION', publicationCode: 'sakal' });
    assert.equal(s.selectedPublicationCode, 'sakal');
    assert.equal(s.selectedEditionCode, null);
    assert.equal(s.selectedPublishDate, null);
    assert.equal(s.dateExplicitlySelected, false);
    assert.equal(s.editions.length, 0);
    assert.equal(s.pages.length, 0);
  });

  it('rejects stale edition and detail responses after rapid publication switching', () => {
    let s = sel.createInitialSelectionState();
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_PUBLICATION', publicationCode: 'sakal' });

    // Stale lokmat response arrives AFTER switching to sakal -> must be ignored!
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13')],
      truncated: false,
    });
    assert.equal(s.selectedPublicationCode, 'sakal');
    assert.equal(s.editions.length, 0);

    // Valid sakal edition loads, stale lokmat detail arrives -> must be ignored!
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'sakal',
      editions: [makeEdition(ED_SAK_PUN_13, 'sakal', 'Sakal', 'pune', '2026-12-13')],
      truncated: false,
    });
    s = sel.newspaperSelectionReducer(s, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_LOK_MUM_13,
      detail: {
        edition: makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13'),
        pages: [makePage(ED_LOK_MUM_13, 1)],
      },
      processingStatus: null,
    });
    assert.equal(s.editionDetail, null);
    assert.equal(s.selectedPageId, null);

    // Request guard confirms monotonic superseding.
    const guard = sel.createRequestGuard();
    const r1 = guard.next('editions');
    const r2 = guard.next('editions');
    assert.equal(guard.isCurrent('editions', r1), false);
    assert.equal(guard.isCurrent('editions', r2), true);
  });

  it('prevents cross-edition page selection leakage and handles historical date lookup merge', () => {
    let s = sel.createInitialSelectionState();
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13')],
      truncated: false,
    });
    s = sel.newspaperSelectionReducer(s, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_LOK_MUM_13,
      detail: {
        edition: makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13'),
        pages: [makePage(ED_LOK_MUM_13, 1)],
      },
      processingStatus: null,
    });
    const oldPageId = s.selectedPageId;
    const foreignPageId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_PAGE', pageId: foreignPageId });
    assert.equal(s.selectedPageId, oldPageId);

    // Historical date outside initial list triggers merge without changing selected date.
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_DATE', publishDate: '2025-11-01' });
    assert.equal(s.activeEditionId, null);
    s = sel.newspaperSelectionReducer(s, {
      type: 'DATE_LOOKUP_SUCCESS',
      publicationCode: 'lokmat',
      publishDate: '2025-11-01',
      matches: [makeEdition(ED_LOK_MUM_01, 'lokmat', 'Lokmat', 'mumbai-city', '2025-11-01')],
    });
    assert.equal(s.activeEditionId, ED_LOK_MUM_01);
    assert.equal(s.selectedPublishDate, '2025-11-01');
  });

  it('paginates listEditions cleanly across batches and flags truncation at maxPages cap (mocked)', async () => {
    const offsets = [];
    const makeBatch = (offset, count) =>
      Array.from({ length: count }, (_, idx) => {
        const n = offset + idx + 1;
        const dd = String((n % 28) + 1).padStart(2, '0');
        const mm = String(((Math.floor(n / 28)) % 12) + 1).padStart(2, '0');
        return makeEdition(
          `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
          'lokmat',
          'Lokmat',
          n % 2 === 0 ? 'pune' : 'mumbai-city',
          `2026-${mm}-${dd}`
        );
      });

    const full = await sel.fetchAuthorizedEditionsPagewise(
      { publication_code: 'lokmat' },
      {
        pageSize: 2,
        maxPages: 3,
        listEditionsImpl: async (p) => {
          offsets.push(p.offset);
          return p.offset === 4 ? makeBatch(p.offset, 1) : makeBatch(p.offset, 2);
        },
      }
    );
    assert.deepEqual(offsets, [0, 2, 4]);
    assert.equal(full.editions.length, 5);
    assert.equal(full.truncated, false);

    const capped = await sel.fetchAuthorizedEditionsPagewise(
      { publication_code: 'lokmat' },
      {
        pageSize: 2,
        maxPages: 2,
        listEditionsImpl: async (p) => makeBatch(p.offset, 2),
      }
    );
    assert.equal(capped.editions.length, 4);
    assert.equal(capped.truncated, true);
  });

  it('verifies disabled-mode NewspaperScreen guard, zero Phase 5C scope creep, and proxy token-bridge note', () => {
    const screenSrc = fs.readFileSync(
      path.join(process.cwd(), 'src', 'components', 'portal', 'NewspaperScreen.tsx'),
      'utf8'
    );
    assert.ok(screenSrc.includes('isNewspaperClientEnabled()'));
    assert.ok(screenSrc.includes('NewspaperLiveBrowser'));
    assert.ok(screenSrc.includes('NEWSPAPER_PUBLICATIONS'), 'Legacy mock data must stay intact when flag is off');

    const hookSrc = fs.readFileSync(
      path.join(process.cwd(), 'src', 'lib', 'newspaper', 'useNewspaperSelection.ts'),
      'utf8'
    );
    assert.ok(!hookSrc.includes('getPageText'), 'Phase 5B must not auto-fetch OCR text');
    assert.ok(!hookSrc.includes('getPageImage('), 'Phase 5B must not eagerly fetch page images');
    assert.ok(!hookSrc.includes('searchContent'), 'Phase 5B must not invoke search');
    assert.ok(!hookSrc.includes('uploadEdition'), 'Phase 5B must not invoke upload');
    assert.ok(!hookSrc.includes('retryFailedPage'), 'Phase 5B must not invoke retry');

    const liveSrc = fs.readFileSync(
      path.join(process.cwd(), 'src', 'components', 'portal', 'newspaper', 'NewspaperLiveBrowser.tsx'),
      'utf8'
    );
    assert.ok(!liveSrc.includes('<img'), 'Phase 5B must not mount full image viewer');
    assert.ok(!liveSrc.includes('NEWSPAPER_PUBLICATIONS'), 'Live mode must never import mock data');
  });

  it('derives image orientation and merges header dimensions cleanly without fabrication (Phase 5B.1)', () => {
    assert.equal(sel.deriveImageOrientation(null, null), null);
    assert.equal(sel.deriveImageOrientation(3957, 6319), 'portrait');
    assert.equal(sel.deriveImageOrientation(7914, 6319), 'landscape');
    assert.equal(sel.deriveImageOrientation(1000, 1000), 'square');
    assert.equal(sel.deriveImageOrientation(0, 500), null);

    let s = sel.createInitialSelectionState();
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
    const ed = makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13');
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [ed],
      truncated: false,
    });
    const spreadPage = makePage(ED_LOK_MUM_13, 1, {
      isDoublePageSpread: true,
      status: 'FAILED',
      ocrTextAvailable: false,
      imageAvailable: true,
    });
    s = sel.newspaperSelectionReducer(s, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_LOK_MUM_13,
      detail: { edition: ed, pages: [spreadPage] },
      processingStatus: null,
    });
    const baseHandoff = sel.buildPhase5CHandoff(s);
    assert.equal(baseHandoff.imageWidthPx, null);
    assert.equal(baseHandoff.imageHeightPx, null);
    assert.equal(baseHandoff.imageOrientation, null);
    assert.equal(baseHandoff.isDoublePageSpread, true);
    assert.equal(baseHandoff.pageStatus, 'FAILED');

    const withHeaders = sel.applyImageMetadataToHandoff(baseHandoff, {
      imageWidthPx: 7914,
      imageHeightPx: 6319,
      sha256: 'b'.repeat(64),
    });
    assert.equal(withHeaders.imageWidthPx, 7914);
    assert.equal(withHeaders.imageHeightPx, 6319);
    assert.equal(withHeaders.imageOrientation, 'landscape');
    assert.equal(withHeaders.imageSha256, 'b'.repeat(64));
  });

  it('handles <100, =100, >100, >500 edition discovery and 1/12/100/101/128-page inventories', async () => {
    const mkSyntheticEditions = (total) =>
      Array.from({ length: total }, (_, idx) => {
        const n = idx + 1;
        const dd = String((n % 28) + 1).padStart(2, '0');
        const mm = String(((Math.floor(n / 28)) % 12) + 1).padStart(2, '0');
        return makeEdition(
          `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
          'lokmat',
          'Lokmat',
          n > 505 ? 'nagpur' : 'mumbai-city',
          `2026-${mm}-${dd}`
        );
      });

    for (const [count, expectedTruncated] of [[42, false], [100, false], [140, false], [510, true]]) {
      const dataset = mkSyntheticEditions(count);
      const res = await sel.fetchAuthorizedEditionsPagewise(
        { publication_code: 'lokmat' },
        {
          pageSize: 100,
          maxPages: 5,
          listEditionsImpl: async (p) => dataset.slice(p.offset, p.offset + p.limit),
        }
      );
      assert.equal(res.truncated, expectedTruncated, `count=${count}`);
      assert.equal(res.editions.length, Math.min(count, 500), `count=${count}`);
    }

    // 1, 12, 100, 101, 128 page inventories sorted numerically without client truncation
    for (const pageCount of [1, 12, 100, 101, 128]) {
      const ed = makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13', {
        expectedPageCount: pageCount,
        completedPages: pageCount,
      });
      const pages = Array.from({ length: pageCount }, (_, i) => pageCount - i).map((num) =>
        makePage(ED_LOK_MUM_13, num, {
          status: num === pageCount ? 'FAILED' : 'COMPLETED',
          ocrTextAvailable: num !== pageCount,
        })
      );
      let st = sel.createInitialSelectionState();
      st = sel.newspaperSelectionReducer(st, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
      st = sel.newspaperSelectionReducer(st, {
        type: 'EDITIONS_LOAD_SUCCESS',
        publicationCode: 'lokmat',
        editions: [ed],
        truncated: false,
      });
      st = sel.newspaperSelectionReducer(st, {
        type: 'DETAIL_LOAD_SUCCESS',
        editionId: ED_LOK_MUM_13,
        detail: { edition: ed, pages },
        processingStatus: null,
      });
      assert.equal(st.pages.length, pageCount);
      assert.equal(st.pages[0].physical_page_number, 1);
      assert.equal(st.pages[pageCount - 1].physical_page_number, pageCount);
      const lastPage = st.pages[pageCount - 1];
      st = sel.newspaperSelectionReducer(st, { type: 'SELECT_PAGE', pageId: lastPage.page_id });
      const h = sel.buildPhase5CHandoff(st);
      assert.equal(h.selectedPageId, lastPage.page_id);
      assert.equal(h.physicalPageNumber, pageCount);
    }

    // 404 message stays neutral (does not claim every 404 means backend disabled)
    const e404 = sel.classifyNewspaperError(
      new NewspaperClientError({ message: 'Not found', status: 404, errorCode: 'NOT_FOUND' })
    );
    assert.equal(e404.kind, 'not_found');
    assert.ok(e404.message.includes('resource or endpoint'));
  });

  it('prevents empty-date re-fetch loop (Bug 1) and callback-induced stuck skeleton (Bug 2)', () => {
    let s = sel.createInitialSelectionState();
    s = sel.newspaperSelectionReducer(s, { type: 'PUBLICATIONS_LOAD_SUCCESS', publications: makePubs() });
    s = sel.newspaperSelectionReducer(s, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [makeEdition(ED_LOK_MUM_13, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-20')],
      truncated: false,
    });
    const prevEditionsRef = s.editions;
    s = sel.newspaperSelectionReducer(s, { type: 'SELECT_DATE', publishDate: '2026-10-10' });
    assert.equal(s.lastDateLookupKey, null);

    // Bug 1: empty matches MUST preserve `editions` array identity and stamp `lastDateLookupKey`
    s = sel.newspaperSelectionReducer(s, {
      type: 'DATE_LOOKUP_SUCCESS',
      publicationCode: 'lokmat',
      publishDate: '2026-10-10',
      matches: [],
    });
    assert.strictEqual(s.editions, prevEditionsRef, 'Empty lookup must keep exact same editions array ref');
    assert.equal(s.lastDateLookupKey, 'lokmat|mumbai-city|2026-10-10');
    assert.equal(s.activeEditionId, null);

    // Bug 2: callbacks in useNewspaperSelection must rely on useEffect cleanup (no premature detailAbort)
    const hookSrc = fs.readFileSync(
      path.join(process.cwd(), 'src', 'lib', 'newspaper', 'useNewspaperSelection.ts'),
      'utf8'
    );
    const selectDateSlice = hookSrc.slice(hookSrc.indexOf('const selectPublishDate'));
    assert.ok(!selectDateSlice.includes('detailAbortRef.current?.abort()'));
    assert.ok(!selectDateSlice.includes("invalidate('detail')"));
    assert.ok(hookSrc.includes('state.lastDateLookupKey === lookupKey'));
  });
});
