import { after, describe, it } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

// Transpile Phase 5C pure TypeScript modules into an isolated temp directory using
// the repo's installed `typescript` devDependency.
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'eureka-np5c-test-'));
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
    .replaceAll("from './client'", "from './client.mjs'")
    .replaceAll("from './selection'", "from './selection.mjs'")
    .replaceAll("from './viewer'", "from './viewer.mjs'")
    .replaceAll("from './search'", "from './search.mjs'");
  const target = path.join(tmpDir, fileName.replace(/\.ts$/, '.mjs'));
  fs.writeFileSync(target, rewritten, 'utf8');
  return pathToFileURL(target).href;
}

const typesMod = await import(transpile('types.ts'));
transpile('config.ts');
transpile('client.ts');
const sel = await import(transpile('selection.ts'));
const viewer = await import(transpile('viewer.ts'));
const search = await import(transpile('search.ts'));

const { NewspaperClientError } = typesMod;

const ED_A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const ED_B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const ED_OUTSIDE_500 = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';

function makeEdition(id, pubCode, pubName, editionCode, publishDate, count = 12) {
  return {
    edition_id: id,
    publication_code: pubCode,
    publication_name: pubName,
    edition_code: editionCode,
    publish_date: publishDate,
    source_type: 'DIRECT_UPLOAD',
    status: 'COMPLETED',
    expected_page_count: count,
    regional_variant: null,
    supplement_label: null,
    completed_pages: count,
    failed_pages: 0,
    pending_or_processing_pages: 0,
    updated_at: '2026-12-20T10:00:00Z',
  };
}

function makePage(editionId, pageNum, opts = {}) {
  const hex = String(pageNum).padStart(12, '0');
  const tag = editionId.slice(0, 8);
  return {
    page_id: opts.pageId ?? `${tag}-0000-4000-8000-${hex}`,
    edition_id: editionId,
    physical_page_number: pageNum,
    printed_page_number: opts.printedPageNumber ?? null,
    supplement_label: opts.supplementLabel ?? null,
    is_double_page_spread: opts.isDoublePageSpread ?? null,
    status: opts.status ?? 'COMPLETED',
    image_available: opts.imageAvailable ?? true,
    image_sha256: opts.imageSha256 ?? 'a'.repeat(64),
    ocr_text_available: opts.ocrTextAvailable ?? true,
    extraction_method: opts.extractionMethod ?? 'OCR',
    ocr_engine: opts.ocrEngine ?? 'paddleocr_gpu',
    ocr_model_version: opts.ocrModelVersion ?? 'PP-OCRv5',
    is_mock: opts.isMock ?? false,
    engine_confidence_score: opts.engineConfidence ?? null,
    accuracy_verified: false,
    attempt_count: 1,
    error_summary: opts.errorSummary ?? null,
  };
}

function makeTextDto(editionId, pageNum, opts = {}) {
  const hex = String(pageNum).padStart(12, '0');
  const tag = editionId.slice(0, 8);
  return {
    page_id: opts.pageId ?? `${tag}-0000-4000-8000-${hex}`,
    edition_id: editionId,
    publication_code: 'lokmat',
    edition_code: 'mumbai-city',
    publish_date: '2026-12-13',
    physical_page_number: pageNum,
    printed_page_number: null,
    status: opts.status ?? 'COMPLETED',
    image_available: opts.imageAvailable ?? true,
    ocr_text_available: opts.ocrTextAvailable ?? true,
    ocr_text: opts.ocrText ?? 'कोकण सागरी महामार्ग ₹५,४०० कोटी २०२६ Mumbai',
    extraction_method: opts.extractionMethod ?? 'OCR',
    ocr_engine: opts.ocrEngine ?? 'paddleocr_gpu',
    ocr_model_version: 'PP-OCRv5',
    is_mock: opts.isMock ?? false,
    engine_confidence_score: opts.engineConfidence ?? null,
    accuracy_verified: false,
    error_summary: opts.errorSummary ?? null,
  };
}

function makeHit(editionId, pageNum, opts = {}) {
  const hex = String(pageNum).padStart(12, '0');
  const tag = editionId.slice(0, 8);
  return {
    publication_code: opts.publicationCode ?? 'lokmat',
    publication_name: opts.publicationName ?? 'Lokmat',
    edition_id: editionId,
    edition_code: opts.editionCode ?? 'mumbai-city',
    publish_date: opts.publishDate ?? '2026-12-13',
    page_id: opts.pageId ?? `${tag}-0000-4000-8000-${hex}`,
    physical_page_number: pageNum,
    extraction_method: 'OCR',
    ocr_engine: 'paddleocr_gpu',
    ocr_model_version: 'PP-OCRv5',
    is_mock: false,
    engine_confidence_score: null,
    accuracy_verified: false,
    snippet: opts.snippet ?? 'कोकण सागरी महामार्ग प्रकल्प',
    match_mode: opts.matchMode ?? 'exact_ilike',
    similarity_score: opts.similarityScore ?? 1.0,
    image_available: true,
  };
}

describe('Phase 5C L1 — Viewer Zoom, Aspect Ratio, Dimension Verification & Memory', () => {
  it('computes fit-width and fit-page scales for portrait broadsheets and wide landscape spreads', () => {
    const portraitWidthScale = viewer.computeZoomScale({
      mode: 'fit-width',
      naturalWidthPx: 3957,
      naturalHeightPx: 6319,
      containerWidthPx: 824,
      containerHeightPx: 700,
      customZoom: 1,
      paddingPx: 24,
    });
    assert.ok(portraitWidthScale > 0.19 && portraitWidthScale < 0.21);

    const spreadFitWidth = viewer.computeZoomScale({
      mode: 'fit-width',
      naturalWidthPx: 7914,
      naturalHeightPx: 6319,
      containerWidthPx: 824,
      containerHeightPx: 700,
      customZoom: 1,
      paddingPx: 24,
    });
    assert.ok(spreadFitWidth > 0.09 && spreadFitWidth < 0.11);

    const portraitFitPage = viewer.computeZoomScale({
      mode: 'fit-page',
      naturalWidthPx: 3957,
      naturalHeightPx: 6319,
      containerWidthPx: 824,
      containerHeightPx: 700,
      customZoom: 1,
      paddingPx: 24,
    });
    assert.ok(portraitFitPage < portraitWidthScale);
  });

  it('steps zoom smoothly from sub-25% fit scales, clamps bounds, and caps giant CSS dimensions', () => {
    assert.equal(viewer.stepZoomScale(0.18, 'in'), 0.25);
    assert.equal(viewer.stepZoomScale(1.0, 'in'), 1.25);
    assert.equal(viewer.stepZoomScale(4.0, 'in'), 4.0);
    assert.equal(viewer.stepZoomScale(0.25, 'out'), 0.25);
    assert.equal(viewer.stepZoomScale(1.5, 'reset'), 1.0);
    assert.equal(viewer.formatZoomPercent(0.2), '20%');

    const capped = viewer.computeDisplayedDimensions(6250, 10035, 3.0);
    assert.ok(capped !== null);
    assert.ok(Math.max(capped.widthPx, capped.heightPx) <= viewer.VIEWER_MAX_RENDERED_SIDE_PX);
    // Aspect ratio preserved closely even when capped.
    const origRatio = 6250 / 10035;
    const dispRatio = capped.widthPx / capped.heightPx;
    assert.ok(Math.abs(origRatio - dispRatio) < 0.002);
  });

  it('verifies header dimensions against decoded dimensions and estimates RGBA memory', () => {
    const match = viewer.deriveDimensionCheck(3957, 6319, 3957, 6319);
    assert.equal(match.status, 'match');
    assert.equal(match.naturalWidthPx, 3957);

    const mismatch = viewer.deriveDimensionCheck(3957, 6319, 2000, 3000);
    assert.equal(mismatch.status, 'mismatch');
    assert.equal(mismatch.naturalWidthPx, 2000);

    assert.equal(viewer.deriveDimensionCheck(3957, 6319, null, null).status, 'header_only');
    assert.equal(viewer.deriveDimensionCheck(null, null, 1200, 800).status, 'decoded_only');
    assert.equal(viewer.deriveDimensionCheck(null, null, null, null).status, 'unavailable');

    const mem6250 = viewer.estimateDecodedMemoryMiB(6250, 10035);
    assert.ok(mem6250 !== null && mem6250 > 235 && mem6250 < 245);
  });

  it('builds stable versioned page identity keys for Phase 5D handoff', () => {
    const key1 = viewer.buildPageViewerIdentityKey(ED_A, 'p1', 'abc123');
    const key2 = viewer.buildPageViewerIdentityKey(ED_A, 'p1', 'def456');
    assert.notEqual(key1, key2);
    assert.equal(viewer.buildPageViewerIdentityKey(null, 'p1', 'abc'), null);
  });
});

describe('Phase 5C L1 — OCR Text Availability & Safe Marathi Highlighting', () => {
  it('classifies independent text states accurately including native PDF and hidden mock text', () => {
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1),
        textDto: null,
        textError: null,
        textLoading: true,
      }),
      'loading'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1),
        textDto: makeTextDto(ED_A, 1, { extractionMethod: 'PDF_TEXT' }),
        textError: null,
        textLoading: false,
      }),
      'native_pdf'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1),
        textDto: makeTextDto(ED_A, 1, { extractionMethod: 'OCR' }),
        textError: null,
        textLoading: false,
      }),
      'available'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1, { isMock: true, ocrTextAvailable: false }),
        textDto: makeTextDto(ED_A, 1, { ocrTextAvailable: false, ocrText: null, isMock: false }),
        textError: null,
        textLoading: false,
      }),
      'mock_hidden'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1, { status: 'FAILED', ocrTextAvailable: false }),
        textDto: makeTextDto(ED_A, 1, { status: 'FAILED', ocrTextAvailable: false, ocrText: null }),
        textError: null,
        textLoading: false,
      }),
      'ocr_failed'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1, { status: 'PROCESSING', ocrTextAvailable: false }),
        textDto: makeTextDto(ED_A, 1, { status: 'PROCESSING', ocrTextAvailable: false, ocrText: null }),
        textError: null,
        textLoading: false,
      }),
      'ocr_processing'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1, { status: 'PENDING', ocrTextAvailable: false }),
        textDto: makeTextDto(ED_A, 1, { status: 'PENDING', ocrTextAvailable: false, ocrText: null }),
        textError: null,
        textLoading: false,
      }),
      'ocr_pending'
    );
    assert.equal(
      viewer.classifyTextAvailability({
        pageMeta: makePage(ED_A, 1),
        textDto: null,
        textError: { kind: 'forbidden', status: 403, errorCode: 'FORBIDDEN', message: 'Denied', canRetry: false },
        textLoading: false,
      }),
      'forbidden'
    );
  });

  it('preserves Devanagari NFC text, numerals, punctuation, and treats HTML/regex metacharacters as plain text', () => {
    const sample = 'मंत्रिमंडळ निर्णय: कोकण महामार्ग (₹५,४०० कोटी) 2026 [टेस्ट] <script>alert(1)</script>';
    const segs = viewer.splitTextForHighlight(sample, 'कोकण महामार्ग');
    assert.equal(segs.map((s) => s.text).join(''), sample.normalize('NFC'));
    assert.deepEqual(
      segs.filter((s) => s.matched).map((s) => s.text),
      ['कोकण महामार्ग']
    );

    // Special regex/HTML characters match literally without throwing or executing markup.
    const specialSegs = viewer.splitTextForHighlight(sample, '<script>alert(1)</script>');
    assert.equal(specialSegs.filter((s) => s.matched).length, 1);
    assert.equal(specialSegs.filter((s) => s.matched)[0].text, '<script>alert(1)</script>');

    // Devanagari decomposed input normalizes to NFC cleanly before matching.
    const decomposed = 'कोकण'.normalize('NFD');
    const normSegs = viewer.splitTextForHighlight('कोकण विभाग', decomposed);
    assert.equal(normSegs.filter((s) => s.matched).length, 1);
  });
});

describe('Phase 5C L1/L2 — Search Request Builder, Date Bounds, Deduplication & Errors', () => {
  it('builds exact edition, current page, and archive search params preserving explicit fuzzy=false', () => {
    const edRes = search.buildSearchRequestParams({
      query: '  कोकण २०२६  ',
      scope: 'current_edition',
      fuzzy: false,
      activeEditionId: ED_A,
      activePhysicalPageNumber: 10,
    });
    assert.equal(edRes.ok, true);
    assert.deepEqual(edRes.params, {
      q: 'कोकण २०२६',
      edition_id: ED_A,
      fuzzy: false,
      limit: 20,
      offset: 0,
    });

    const pageRes = search.buildSearchRequestParams({
      query: 'Mumbai',
      scope: 'current_page',
      fuzzy: true,
      activeEditionId: ED_A,
      activePhysicalPageNumber: 10,
    });
    assert.equal(pageRes.ok, true);
    assert.equal(pageRes.params.physical_page_number, 10);
    assert.equal(pageRes.params.fuzzy, true);

    const archRes = search.buildSearchRequestParams({
      query: 'पाणी पुरवठा',
      scope: 'archive',
      fuzzy: false,
      activeEditionId: ED_A,
      activePhysicalPageNumber: 1,
      publicationCode: 'lokmat',
      editionCode: 'mumbai-city',
      dateFrom: '2026-12-01',
      dateTo: '2026-12-30',
    });
    assert.equal(archRes.ok, true);
    assert.equal(archRes.params.edition_id, undefined);
    // Default archive filter searches ALL authorized publications & editions (S7 fix).
    assert.equal(archRes.params.publication_code, undefined);
    assert.equal(archRes.params.edition_code, undefined);
    assert.equal(archRes.params.date_from, '2026-12-01');
    assert.equal(archRes.params.date_to, '2026-12-30');
    assert.equal(archRes.params.fuzzy, false);

    const archPubRes = search.buildSearchRequestParams({
      query: 'पाणी पुरवठा',
      scope: 'archive',
      archiveFilter: 'publication',
      fuzzy: false,
      activeEditionId: ED_A,
      activePhysicalPageNumber: 1,
      publicationCode: 'lokmat',
      editionCode: 'mumbai-city',
    });
    assert.equal(archPubRes.ok, true);
    assert.equal(archPubRes.params.publication_code, 'lokmat');
    assert.equal(archPubRes.params.edition_code, undefined);

    const archEdRes = search.buildSearchRequestParams({
      query: 'पाणी पुरवठा',
      scope: 'archive',
      archiveFilter: 'edition',
      fuzzy: false,
      activeEditionId: ED_A,
      activePhysicalPageNumber: 1,
      publicationCode: 'lokmat',
      editionCode: 'mumbai-city',
    });
    assert.equal(archEdRes.ok, true);
    assert.equal(archEdRes.params.publication_code, 'lokmat');
    assert.equal(archEdRes.params.edition_code, 'mumbai-city');
  });

  it('rejects empty queries, reversed date ranges, and archive windows exceeding 30 days', () => {
    const empty = search.buildSearchRequestParams({
      query: '   ',
      scope: 'archive',
      fuzzy: false,
      activeEditionId: null,
      activePhysicalPageNumber: null,
    });
    assert.equal(empty.ok, false);
    assert.equal(empty.error.kind, 'empty_query');

    const reversed = search.buildSearchRequestParams({
      query: 'test',
      scope: 'archive',
      fuzzy: false,
      activeEditionId: null,
      activePhysicalPageNumber: null,
      dateFrom: '2026-12-20',
      dateTo: '2026-12-10',
    });
    assert.equal(reversed.ok, false);
    assert.equal(reversed.error.kind, 'invalid_date_range');

    const tooWide = search.buildSearchRequestParams({
      query: 'test',
      scope: 'archive',
      fuzzy: false,
      activeEditionId: null,
      activePhysicalPageNumber: null,
      dateFrom: '2026-11-01',
      dateTo: '2026-12-05',
    });
    assert.equal(tooWide.ok, false);
    assert.equal(tooWide.error.kind, 'invalid_date_range');
  });

  it('deduplicates paginated hits by page_id and classifies SEARCH_TIMEOUT accurately', () => {
    const h1 = makeHit(ED_A, 1);
    const h2 = makeHit(ED_A, 10);
    const h2Dup = makeHit(ED_A, 10, { snippet: 'duplicate' });
    const h3 = makeHit(ED_B, 3);
    const merged = search.mergeSearchHitsUnique([h1, h2], [h2Dup, h3]);
    assert.deepEqual(merged.map((h) => h.page_id), [h1.page_id, h2.page_id, h3.page_id]);
    assert.equal(merged[1].snippet, h2.snippet);

    const timeoutErr = search.classifySearchError(
      new NewspaperClientError({
        message: 'Search timed out',
        status: 503,
        errorCode: 'SEARCH_TIMEOUT',
        isTimeout: true,
        isRetryable: true,
      })
    );
    assert.equal(timeoutErr.kind, 'timeout');
    assert.equal(timeoutErr.canRetry, true);

    const state0 = search.createInitialSearchState();
    const s1 = search.newspaperSearchReducer(state0, {
      type: 'SEARCH_START',
      query: 'कोकण',
      scope: 'current_edition',
      archiveFilter: 'all',
      fuzzy: false,
      editionId: ED_A,
      physicalPageNumber: null,
      dateFrom: null,
      dateTo: null,
    });
    const s2 = search.newspaperSearchReducer(s1, {
      type: 'SEARCH_SUCCESS',
      append: false,
      response: {
        query_normalized: 'कोकण',
        count: 1,
        limit: 20,
        offset: 0,
        has_more: true,
        fuzzy_applied: false,
        effective_date_from: '2026-12-13',
        effective_date_to: '2026-12-13',
        hits: [h1],
      },
    });
    assert.equal(s2.hasMore, true);
    assert.equal(s2.offset, 1);
    const s3 = search.newspaperSearchReducer(s2, {
      type: 'SEARCH_SUCCESS',
      append: true,
      response: {
        query_normalized: 'कोकण',
        count: 1,
        limit: 20,
        offset: 1,
        has_more: false,
        fuzzy_applied: true,
        effective_date_from: '2026-12-13',
        effective_date_to: '2026-12-13',
        hits: [h1, h2],
      },
    });
    assert.equal(s3.hits.length, 2);
    assert.equal(s3.hasMore, false);
    assert.equal(s3.fuzzyApplied, true);
  });
});

describe('Phase 5C L2 — Cross-Edition Search Navigation Without Resetting to Page 1', () => {
  it('navigates directly to Page 10 of a different edition outside the cached discovery batch', () => {
    const pagesA = Array.from({ length: 12 }, (_, i) => makePage(ED_A, i + 1));
    const pagesOut = Array.from({ length: 12 }, (_, i) => makePage(ED_OUTSIDE_500, i + 1));
    const targetPage10 = pagesOut[9];

    let state = sel.createInitialSelectionState();
    state = sel.newspaperSelectionReducer(state, {
      type: 'PUBLICATIONS_LOAD_SUCCESS',
      publications: [
        { code: 'lokmat', display_name: 'Lokmat', language: 'mr', is_active: true },
        { code: 'sakal', display_name: 'Sakal', language: 'mr', is_active: true },
      ],
    });
    state = sel.newspaperSelectionReducer(state, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [makeEdition(ED_A, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13')],
      truncated: false,
    });
    state = sel.newspaperSelectionReducer(state, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_A,
      detail: {
        edition: makeEdition(ED_A, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13'),
        pages: pagesA,
      },
      processingStatus: null,
    });
    assert.equal(state.selectedPageId, pagesA[0].page_id);

    // Click search hit belonging to a different publication & historical edition outside cached rows.
    state = sel.newspaperSelectionReducer(state, {
      type: 'NAVIGATE_TO_SEARCH_RESULT',
      publicationCode: 'sakal',
      editionCode: 'pune',
      publishDate: '2026-11-02',
      editionId: ED_OUTSIDE_500,
      pageId: targetPage10.page_id,
    });
    assert.equal(state.activeEditionId, ED_OUTSIDE_500);
    assert.equal(state.pendingTargetPageId, targetPage10.page_id);
    assert.equal(state.selectedPageId, null);

    // Even when EDITIONS_LOAD_SUCCESS for 'sakal' returns an unrelated recent edition (truncated),
    // the pinned search-result target MUST remain intact.
    state = sel.newspaperSelectionReducer(state, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'sakal',
      editions: [makeEdition(ED_B, 'sakal', 'Sakal', 'kolhapur', '2026-12-20')],
      truncated: true,
    });
    assert.equal(state.activeEditionId, ED_OUTSIDE_500);
    assert.equal(state.pendingTargetPageId, targetPage10.page_id);

    // When DETAIL_LOAD_SUCCESS resolves for ED_OUTSIDE_500, Page 10 is selected (NOT Page 1!).
    state = sel.newspaperSelectionReducer(state, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_OUTSIDE_500,
      detail: {
        edition: makeEdition(ED_OUTSIDE_500, 'sakal', 'Sakal', 'pune', '2026-11-02'),
        pages: pagesOut,
      },
      processingStatus: null,
    });
    assert.equal(state.selectedPageId, targetPage10.page_id);
    assert.equal(state.pendingTargetEditionId, null);
    assert.equal(state.pendingTargetPageId, null);
    assert.ok(state.editions.some((e) => e.edition_id === ED_OUTSIDE_500));
  });

  it('switches page directly inside the already-loaded edition without triggering detailLoading', () => {
    const pagesA = Array.from({ length: 12 }, (_, i) => makePage(ED_A, i + 1));
    let state = sel.createInitialSelectionState();
    state = sel.newspaperSelectionReducer(state, {
      type: 'PUBLICATIONS_LOAD_SUCCESS',
      publications: [{ code: 'lokmat', display_name: 'Lokmat', language: 'mr', is_active: true }],
    });
    state = sel.newspaperSelectionReducer(state, {
      type: 'EDITIONS_LOAD_SUCCESS',
      publicationCode: 'lokmat',
      editions: [makeEdition(ED_A, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13')],
      truncated: false,
    });
    state = sel.newspaperSelectionReducer(state, {
      type: 'DETAIL_LOAD_SUCCESS',
      editionId: ED_A,
      detail: {
        edition: makeEdition(ED_A, 'lokmat', 'Lokmat', 'mumbai-city', '2026-12-13'),
        pages: pagesA,
      },
      processingStatus: null,
    });
    state = sel.newspaperSelectionReducer(state, {
      type: 'NAVIGATE_TO_SEARCH_RESULT',
      publicationCode: 'lokmat',
      editionCode: 'mumbai-city',
      publishDate: '2026-12-13',
      editionId: ED_A,
      pageId: pagesA[9].page_id,
    });
    assert.equal(state.detailLoading, false);
    assert.equal(state.selectedPageId, pagesA[9].page_id);
  });
});

describe('Phase 5C.1 L1/L2 — Preview Selection, Coordinate Mapping & Proxy Variant Support', () => {
  it('chooses preview by default only when preview_available === true, else original', () => {
    assert.equal(viewer.chooseDefaultImageVariant({ ...makePage(ED_A, 1), preview_available: true }), 'preview');
    assert.equal(viewer.chooseDefaultImageVariant({ ...makePage(ED_A, 1), preview_available: false }), 'original');
    assert.equal(viewer.chooseDefaultImageVariant(makePage(ED_A, 1)), 'original');
    assert.equal(viewer.chooseDefaultImageVariant(null), 'original');
  });

  it('maps preview and original display rectangles accurately across zoom, spread, scroll offset, and CSS cap', () => {
    // 1. Portrait Lokmat (3957x6319) delivered via 1879x3000 preview inside Fit Width client rect (100, 120, 791.4 x 1263.8)
    const vpPreview = {
      editionId: ED_A,
      pageId: 'p1',
      physicalPageNumber: 1,
      representation: 'preview',
      originalImageSha256: 'a'.repeat(64),
      imageSha256: 'b'.repeat(64),
      originalWidthPx: 3957,
      originalHeightPx: 6319,
      deliveredWidthPx: 1879,
      deliveredHeightPx: 3000,
      naturalWidthPx: 1879,
      naturalHeightPx: 3000,
      displayedWidthPx: 791,
      displayedHeightPx: 1264,
      zoomScale: 0.2,
      zoomMode: 'fit-width',
      scrollLeft: 42,
      scrollTop: 310,
      imageBoundingRect: { x: 100, y: 120, width: 791.4, height: 1263.8 },
    };

    // Full-image selection in client coordinates maps to exact [0, 0, 3957, 6319] (no scroll/DPR double-counting).
    const full = viewer.mapDisplayRectToOriginalPixels({
      selectionRect: { x: 100, y: 120, width: 791.4, height: 1263.8 },
      viewport: vpPreview,
      coordinateSpace: 'client',
      expectedIdentity: {
        editionId: ED_A,
        pageId: 'p1',
        representation: 'preview',
        originalImageSha256: 'a'.repeat(64),
      },
    });
    assert.equal(full.ok, true);
    assert.deepEqual(full.originalRect, { x: 0, y: 0, width: 3957, height: 6319 });
    assert.equal(full.clamped, false);

    // Sub-rect in dense Loksatta (6250x10035) preview under zoomed viewport clamps boundary cleanly.
    const vpLoksatta = {
      ...vpPreview,
      originalWidthPx: 6250,
      originalHeightPx: 10035,
      deliveredWidthPx: 1868,
      deliveredHeightPx: 3000,
      imageBoundingRect: { x: 50, y: 80, width: 1250, height: 2007 },
    };
    const partial = viewer.mapDisplayRectToOriginalPixels({
      selectionRect: { x: 300, y: 280, width: 200, height: 400 },
      viewport: vpLoksatta,
      coordinateSpace: 'client',
    });
    assert.equal(partial.ok, true);
    assert.deepEqual(partial.originalRect, { x: 1250, y: 1000, width: 1000, height: 2000 });

    // Overshooting selection clamps cleanly and flags clamped=true.
    const clampedRes = viewer.mapDisplayRectToOriginalPixels({
      selectionRect: { x: 0, y: 0, width: 200, height: 200 },
      viewport: vpLoksatta,
      coordinateSpace: 'client',
    });
    assert.equal(clampedRes.ok, true);
    assert.equal(clampedRes.clamped, true);
    assert.equal(clampedRes.originalRect.x, 0);
    assert.equal(clampedRes.originalRect.y, 0);

    // Rejects stale identity, representation change, zero-size, negative, NaN, and out-of-bounds rects.
    assert.equal(
      viewer.mapDisplayRectToOriginalPixels({
        selectionRect: { x: 100, y: 120, width: 50, height: 50 },
        viewport: vpPreview,
        expectedIdentity: { editionId: ED_A, pageId: 'p1', representation: 'original' },
      }).code,
      'STALE_IDENTITY'
    );
    assert.equal(
      viewer.mapDisplayRectToOriginalPixels({
        selectionRect: { x: 100, y: 120, width: 0, height: 50 },
        viewport: vpPreview,
      }).code,
      'INVALID_RECT'
    );
    assert.equal(
      viewer.mapDisplayRectToOriginalPixels({
        selectionRect: { x: 100, y: 120, width: -10, height: 50 },
        viewport: vpPreview,
      }).code,
      'INVALID_RECT'
    );
    assert.equal(
      viewer.mapDisplayRectToOriginalPixels({
        selectionRect: { x: 2000, y: 2000, width: 50, height: 50 },
        viewport: vpPreview,
      }).code,
      'OUT_OF_BOUNDS'
    );

    // Landscape spread (7914x6319) maps accurately using independent X/Y scales.
    const vpSpread = {
      ...vpPreview,
      representation: 'original',
      originalWidthPx: 7914,
      originalHeightPx: 6319,
      deliveredWidthPx: 7914,
      deliveredHeightPx: 6319,
      imageBoundingRect: { x: 0, y: 0, width: 791.4, height: 631.9 },
    };
    const spreadHit = viewer.mapDisplayRectToOriginalPixels({
      selectionRect: { x: 100, y: 50, width: 200, height: 100 },
      viewport: vpSpread,
      coordinateSpace: 'client',
    });
    assert.equal(spreadHit.ok, true);
    assert.deepEqual(spreadHit.originalRect, { x: 1000, y: 500, width: 2000, height: 1000 });
  });

  it('builds variant URLs cleanly and parses representation headers in client.ts', async () => {
    const clientMod = await import(transpile('client.ts'));
    const pId = '11111111-1111-4111-8111-000000000010';
    assert.equal(
      clientMod.getPageImageUrl(ED_A, pId, '/api/newspaper'),
      `/api/newspaper/editions/${ED_A}/pages/${pId}/image`
    );
    assert.equal(
      clientMod.getPageImageUrl(ED_A, pId, '/api/newspaper', 'preview'),
      `/api/newspaper/editions/${ED_A}/pages/${pId}/image?variant=preview`
    );

    const mockFetch = async () =>
      new Response(new Uint8Array([82, 73, 70, 70]), {
        status: 200,
        headers: {
          'Content-Type': 'image/webp',
          ETag: `"${'b'.repeat(64)}"`,
          'X-Physical-Page-Number': '10',
          'X-Image-Width-Px': '1879',
          'X-Image-Height-Px': '3000',
          'X-Image-Representation': 'preview',
          'X-Original-Image-Sha256': 'a'.repeat(64),
          'X-Original-Image-Width-Px': '3957',
          'X-Original-Image-Height-Px': '6319',
          'X-Preview-Available': 'true',
          'Cache-Control': 'private, no-store',
        },
      });
    const res = await clientMod.getPageImage(ED_A, pId, { variant: 'preview', fetchImpl: mockFetch });
    assert.equal(res.representation, 'preview');
    assert.equal(res.contentType, 'image/webp');
    assert.equal(res.imageWidthPx, 1879);
    assert.equal(res.imageHeightPx, 3000);
    assert.equal(res.originalWidthPx, 3957);
    assert.equal(res.originalHeightPx, 6319);
    assert.equal(res.originalSha256, 'a'.repeat(64));
    assert.equal(res.sha256, 'b'.repeat(64));
    assert.equal(res.previewAvailable, true);
  });

  it('classifies ASSET_UNAVAILABLE and PREVIEW_UNAVAILABLE cleanly without feature-flag confusion', () => {
    const assetErr = sel.classifyNewspaperError(
      new NewspaperClientError({
        message: 'Rendered page image is not yet available.',
        status: 404,
        errorCode: 'ASSET_UNAVAILABLE',
      })
    );
    assert.equal(assetErr.kind, 'not_found');
    assert.equal(assetErr.message, 'Rendered page image is not yet available.');
    assert.equal(assetErr.message.includes('NEWSPAPER_PIPELINE_ENABLED'), false);

    const prevErr = sel.classifyNewspaperError(
      new NewspaperClientError({
        message: 'Preview image is not available for this page.',
        status: 404,
        errorCode: 'PREVIEW_UNAVAILABLE',
      })
    );
    assert.equal(prevErr.kind, 'not_found');
    assert.equal(prevErr.message, 'Preview image is not available for this page.');
    assert.equal(prevErr.canRetry, false);

    const corruptErr = sel.classifyNewspaperError(
      new NewspaperClientError({
        message: 'Preview image failed integrity verification.',
        status: 422,
        errorCode: 'PREVIEW_CORRUPT',
      })
    );
    assert.equal(corruptErr.kind, 'not_found');
    assert.equal(corruptErr.canRetry, false);
    assert.ok(corruptErr.message.includes('Load the original image'));
  });
});
