/**
 * Phase 5D — Manual Newspaper Clipping L1 & L2 Verification Suite.
 *
 * Covers:
 * - Preview-to-original & original-to-original coordinate conversion
 * - Reverse drag, boundary clamping, Fit Width / Fit Page / Zoom / Scroll / Landscape / CSS cap
 * - Minimum selection, source budget (~63 MP Loksatta OK), output budget (16 MP limit), stale identity
 * - Keyboard preset/move/resize clamping
 * - Filename sanitization & source attribution without fabricated printed pages
 * - L2 deterministic 4-quadrant pixel extraction from preview -> original, original-view reuse
 *   (0 extra downloads), late cancellation + object URL cleanup, and version-mismatch rejection.
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { after, describe, it } from 'node:test';
import { pathToFileURL } from 'node:url';
import zlib from 'node:zlib';
import ts from 'typescript';

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'eureka-np5d-test-'));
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
    .replaceAll("from './clipping'", "from './clipping.mjs'");
  const target = path.join(tmpDir, fileName.replace(/\.ts$/, '.mjs'));
  fs.writeFileSync(target, rewritten, 'utf8');
  return pathToFileURL(target).href;
}

transpile('types.ts');
transpile('config.ts');
transpile('client.ts');
transpile('selection.ts');
const viewer = await import(transpile('viewer.ts'));
const clipping = await import(transpile('clipping.ts'));
const cropper = await import(transpile('clipCropper.ts'));

const ED_A = '11111111-1111-4111-8111-111111111111';
const ED_B = '22222222-2222-4222-8222-222222222222';
const PAGE_1 = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const PAGE_2 = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const SHA_ORIG = 'a'.repeat(64);
const SHA_OTHER = 'b'.repeat(64);

const BASE_SOURCE_META = {
  publicationCode: 'lokmat',
  publicationName: 'Lokmat',
  regionalEditionCode: 'mumbai-city',
  publishDate: '2026-12-21',
  physicalPageNumber: 2,
  printedPageNumber: null,
};

function makeViewport(overrides = {}) {
  return {
    editionId: ED_A,
    pageId: PAGE_1,
    physicalPageNumber: 2,
    representation: 'preview',
    originalImageSha256: SHA_ORIG,
    imageSha256: SHA_OTHER,
    originalWidthPx: 2550,
    originalHeightPx: 3301,
    deliveredWidthPx: 2317,
    deliveredHeightPx: 3000,
    naturalWidthPx: 2317,
    naturalHeightPx: 3000,
    displayedWidthPx: 600,
    displayedHeightPx: 777,
    zoomScale: 0.24,
    zoomMode: 'fit-width',
    scrollLeft: 0,
    scrollTop: 0,
    imageBoundingRect: { x: 40, y: 120, width: 600, height: 777 },
    ...overrides,
  };
}

// --- Deterministic synthetic 4-quadrant RGBA PNG builder & decoder (L2 pixel proof) ---
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) {
    c ^= buf[i];
    for (let k = 0; k < 8; k += 1) {
      c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    }
  }
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crcBuf]);
}

function encodeRgbaPng(width, height, rgba) {
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;

  const stride = width * 4;
  const raw = Buffer.alloc(height * (1 + stride));
  for (let y = 0; y < height; y += 1) {
    const rowStart = y * (1 + stride);
    raw[rowStart] = 0; // filter None
    rgba.copy(raw, rowStart + 1, y * stride, (y + 1) * stride);
  }
  const idat = zlib.deflateSync(raw);
  return Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

function decodeRgbaPng(pngBuffer) {
  let offset = 8;
  let width = 0;
  let height = 0;
  const idats = [];
  while (offset < pngBuffer.length) {
    const len = pngBuffer.readUInt32BE(offset);
    const type = pngBuffer.toString('ascii', offset + 4, offset + 8);
    const data = pngBuffer.subarray(offset + 8, offset + 8 + len);
    if (type === 'IHDR') {
      width = data.readUInt32BE(0);
      height = data.readUInt32BE(4);
    } else if (type === 'IDAT') {
      idats.push(data);
    } else if (type === 'IEND') {
      break;
    }
    offset += 12 + len;
  }
  const raw = zlib.inflateSync(Buffer.concat(idats));
  const stride = width * 4;
  const rgba = Buffer.alloc(width * height * 4);
  for (let y = 0; y < height; y += 1) {
    const rowStart = y * (1 + stride) + 1;
    raw.copy(rgba, y * stride, rowStart, rowStart + stride);
  }
  return { width, height, rgba };
}

function makeFourQuadrantPng(width, height) {
  const rgba = Buffer.alloc(width * height * 4);
  const halfW = Math.floor(width / 2);
  const halfH = Math.floor(height / 2);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const idx = (y * width + x) * 4;
      if (x < halfW && y < halfH) {
        // Top-left: Red
        rgba[idx] = 220;
        rgba[idx + 1] = 20;
        rgba[idx + 2] = 20;
      } else if (x >= halfW && y < halfH) {
        // Top-right: Green
        rgba[idx] = 20;
        rgba[idx + 1] = 200;
        rgba[idx + 2] = 40;
      } else if (x < halfW && y >= halfH) {
        // Bottom-left: Blue
        rgba[idx] = 30;
        rgba[idx + 1] = 60;
        rgba[idx + 2] = 230;
      } else {
        // Bottom-right: Yellow
        rgba[idx] = 240;
        rgba[idx + 1] = 210;
        rgba[idx + 2] = 10;
      }
      rgba[idx + 3] = 255;
    }
  }
  return encodeRgbaPng(width, height, rgba);
}

describe('Phase 5D L1 — Pointer Drag, Boundary Clamping & Coordinate Correctness', () => {
  it('supports drag in reverse directions and clamps selections cleanly to image bounds', () => {
    const box = { x: 100, y: 80, width: 500, height: 700 };

    // Bottom-right to top-left drag slightly extending outside top/right edges
    const drag = clipping.normalizePointerDragToImageRect({
      startClientX: 640,
      startClientY: 380,
      currentClientX: 250,
      currentClientY: 40,
      imageBoundingRect: box,
    });
    assert.ok(drag);
    assert.equal(drag.clamped, true);
    assert.deepEqual(drag.rect, { x: 150, y: 0, width: 350, height: 300 });

    // Wholly outside image -> null
    const outside = clipping.normalizePointerDragToImageRect({
      startClientX: 10,
      startClientY: 10,
      currentClientX: 80,
      currentClientY: 60,
      imageBoundingRect: box,
    });
    assert.equal(outside, null);
  });

  it('maps preview, original, zoomed/scrolled, landscape spread, and CSS-capped selections accurately', () => {
    // 1. Preview (2317x3000) -> Original (2550x3301) displayed at 600x777
    const previewVp = makeViewport();
    const res1 = clipping.validateAndPrepareClipping({
      selectionRect: { x: 120, y: 155, width: 200, height: 259 },
      viewport: previewVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(res1.ok, true);
    assert.deepEqual(res1.originalRect, {
      x: Math.floor(120 * (2550 / 600)),
      y: Math.floor(155 * (3301 / 777)),
      width: Math.ceil(320 * (2550 / 600)) - Math.floor(120 * (2550 / 600)),
      height: Math.ceil(414 * (3301 / 777)) - Math.floor(155 * (3301 / 777)),
    });
    assert.equal(res1.snapshot.representation, 'preview');

    // 2. Same page switched to Original & scrolled in client space (scroll must NOT double-count!)
    const clientVp = makeViewport({
      representation: 'original',
      imageSha256: SHA_ORIG,
      deliveredWidthPx: 2550,
      deliveredHeightPx: 3301,
      naturalWidthPx: 2550,
      naturalHeightPx: 3301,
      displayedWidthPx: 1275,
      displayedHeightPx: 1651,
      zoomScale: 0.5,
      zoomMode: 'custom',
      scrollLeft: 320,
      scrollTop: 500,
      imageBoundingRect: { x: -120, y: -380, width: 1275, height: 1651 },
    });
    const resClient = clipping.validateAndPrepareClipping({
      selectionRect: { x: 80, y: 20, width: 200, height: 150 },
      coordinateSpace: 'client',
      viewport: clientVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(resClient.ok, true);
    assert.deepEqual(resClient.originalRect, {
      x: Math.floor(200 * (2550 / 1275)),
      y: Math.floor(400 * (3301 / 1651)),
      width: Math.ceil(400 * (2550 / 1275)) - Math.floor(200 * (2550 / 1275)),
      height: Math.ceil(550 * (3301 / 1651)) - Math.floor(400 * (3301 / 1651)),
    });

    // 3. Landscape 7914x6319 double-page spread under CSS rendered-side cap
    const landscapeVp = makeViewport({
      representation: 'preview',
      originalWidthPx: 7914,
      originalHeightPx: 6319,
      deliveredWidthPx: 3000,
      deliveredHeightPx: 2395,
      naturalWidthPx: 3000,
      naturalHeightPx: 2395,
      displayedWidthPx: 16000,
      displayedHeightPx: 12775,
      imageBoundingRect: { x: 0, y: 0, width: 16000, height: 12775 },
    });
    const resLandscape = clipping.validateAndPrepareClipping({
      selectionRect: { x: 8000, y: 0, width: 4000, height: 4000 },
      viewport: landscapeVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(resLandscape.ok, true);
    assert.ok(resLandscape.originalRect.x >= 3956 && resLandscape.originalRect.x <= 3958);
    assert.ok(resLandscape.originalRect.width <= 7914);
  });

  it('enforces minimum size, ~63 MP source allowance, 16 MP output limit, and stale identity guard', () => {
    const vp = makeViewport();

    const tiny = clipping.validateAndPrepareClipping({
      selectionRect: { x: 10, y: 10, width: 12, height: 40 },
      viewport: vp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(tiny.ok, false);
    assert.equal(tiny.error.code, 'SELECTION_TOO_SMALL');

    // Full Loksatta 6250x10035 (~62.7 MP) allows modest clip cleanly
    const loksattaVp = makeViewport({
      originalWidthPx: 6250,
      originalHeightPx: 10035,
      deliveredWidthPx: 1868,
      deliveredHeightPx: 3000,
      naturalWidthPx: 1868,
      naturalHeightPx: 3000,
      displayedWidthPx: 625,
      displayedHeightPx: 1004,
      imageBoundingRect: { x: 0, y: 0, width: 625, height: 1004 },
    });
    const modestCrop = clipping.validateAndPrepareClipping({
      selectionRect: { x: 100, y: 100, width: 150, height: 150 },
      viewport: loksattaVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(modestCrop.ok, true);

    // Nearly whole Loksatta page (~62.7 MP output) rejected cleanly before canvas allocation
    const hugeCrop = clipping.validateAndPrepareClipping({
      selectionRect: { x: 0, y: 0, width: 600, height: 950 },
      viewport: loksattaVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(hugeCrop.ok, false);
    assert.equal(hugeCrop.error.code, 'OVERSIZED_SELECTION');

    // Source exceeding 70 MP rejected cleanly
    const hugeSource = clipping.validateAndPrepareClipping({
      selectionRect: { x: 10, y: 10, width: 100, height: 100 },
      viewport: makeViewport({ originalWidthPx: 9000, originalHeightPx: 9000 }),
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(hugeSource.ok, false);
    assert.equal(hugeSource.error.code, 'OVERSIZED_SOURCE');

    // Stale page or version rejected cleanly
    const stale = clipping.validateAndPrepareClipping({
      selectionRect: { x: 10, y: 10, width: 100, height: 100 },
      viewport: vp,
      sourceMeta: BASE_SOURCE_META,
      expectedIdentity: {
        editionId: ED_B,
        pageId: PAGE_2,
        representation: 'preview',
        originalImageSha256: SHA_ORIG,
      },
    });
    assert.equal(stale.ok, false);
    assert.equal(stale.error.code, 'STALE_IDENTITY');
  });

  it('provides bounded keyboard preset selection and arrow move/resize adjustments', () => {
    const preset = clipping.createCenteredDefaultSelection(600, 800);
    assert.ok(preset);
    assert.deepEqual(preset, { x: 150, y: 260, width: 300, height: 280 });

    const moved = clipping.adjustSelectionRectByKeyboard({
      rect: preset,
      displayedWidthPx: 600,
      displayedHeightPx: 800,
      dx: 1000,
      dy: -1000,
      resize: false,
    });
    assert.deepEqual(moved, { x: 300, y: 0, width: 300, height: 280 });

    const shrunk = clipping.adjustSelectionRectByKeyboard({
      rect: moved,
      displayedWidthPx: 600,
      displayedHeightPx: 800,
      dx: -500,
      dy: -500,
      resize: true,
    });
    assert.deepEqual(shrunk, { x: 300, y: 0, width: 16, height: 16 });
  });

  it('builds sanitized source-attributed filenames and keeps printedPageNumber strictly null when absent', () => {
    const filename = clipping.buildClippingFilename({
      publicationCode: 'lokmat/../evil',
      regionalEditionCode: 'Mumbai City!@#',
      publishDate: '2026-12-21',
      physicalPageNumber: 2,
    });
    assert.equal(filename, 'lokmat-evil_mumbai-city_2026-12-21_page-02_clip.png');

    const attr = clipping.buildClippingAttribution(
      {
        editionId: ED_A,
        pageId: PAGE_1,
        physicalPageNumber: 2,
        printedPageNumber: null,
        publicationCode: 'lokmat',
        publicationName: 'Lokmat',
        regionalEditionCode: 'mumbai-city',
        publishDate: '2026-12-21',
        representation: 'preview',
        originalImageSha256: SHA_ORIG,
        originalWidthPx: 2550,
        originalHeightPx: 3301,
        displayedWidthPx: 600,
        displayedHeightPx: 777,
        zoomScale: 0.24,
      },
      { x: 10, y: 20, width: 300, height: 400 },
      { reusedExistingOriginal: false }
    );
    assert.equal(attr.printedPageNumber, null);
    assert.equal(attr.filename, 'lokmat_mumbai-city_2026-12-21_page-02_clip.png');
  });
});

describe('Phase 5D L2 — Deterministic Pixel Cropping, Reuse, Identity Guard & Cancellation', () => {
  it('selects on reduced preview, fetches original on confirmation, and extracts exact quadrant pixels', async () => {
    // Authoritative 200x100 PNG with 4 exact color quadrants; viewer displays 100x50 preview!
    const origPng = makeFourQuadrantPng(200, 100);
    const previewVp = makeViewport({
      representation: 'preview',
      originalWidthPx: 200,
      originalHeightPx: 100,
      deliveredWidthPx: 100,
      deliveredHeightPx: 50,
      naturalWidthPx: 100,
      naturalHeightPx: 50,
      displayedWidthPx: 100,
      displayedHeightPx: 50,
      imageBoundingRect: { x: 0, y: 0, width: 100, height: 50 },
    });

    // User selects top-right quadrant [50..100, 0..25] on 100x50 preview -> maps to [100..200, 0..50] on 200x100 original (Green!)
    const prep = clipping.validateAndPrepareClipping({
      selectionRect: { x: 50, y: 0, width: 50, height: 25 },
      viewport: previewVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(prep.ok, true);
    assert.deepEqual(prep.originalRect, { x: 100, y: 0, width: 100, height: 50 });

    let fetchCalls = 0;
    const activeUrls = new Set();
    const ac = new AbortController();

    const artifact = await cropper.generateOriginalResolutionClip({
      snapshot: prep.snapshot,
      originalRect: prep.originalRect,
      signal: ac.signal,
      deps: {
        fetchOriginalImage: async () => {
          fetchCalls += 1;
          return {
            blob: new Blob([origPng], { type: 'image/png' }),
            contentType: 'image/png',
            contentLength: origPng.length,
            cacheControl: 'private, no-store',
            etag: `"${SHA_ORIG}"`,
            sha256: SHA_ORIG,
            xContentTypeOptions: 'nosniff',
            physicalPageNumber: 2,
            imageWidthPx: 200,
            imageHeightPx: 100,
            representation: 'original',
            originalSha256: SHA_ORIG,
            originalWidthPx: 200,
            originalHeightPx: 100,
            previewAvailable: true,
          };
        },
        decodeAndCropBlob: async (blob, rect, expW, expH) => {
          const decoded = decodeRgbaPng(Buffer.from(await blob.arrayBuffer()));
          assert.equal(decoded.width, expW);
          assert.equal(decoded.height, expH);
          const cropBuf = Buffer.alloc(rect.width * rect.height * 4);
          for (let row = 0; row < rect.height; row += 1) {
            const srcStart = ((rect.y + row) * decoded.width + rect.x) * 4;
            decoded.rgba.copy(cropBuf, row * rect.width * 4, srcStart, srcStart + rect.width * 4);
          }
          const outPng = encodeRgbaPng(rect.width, rect.height, cropBuf);
          return new Blob([outPng], { type: 'image/png' });
        },
        createObjectUrl: (b) => {
          const u = `blob:test-clip/${b.size}`;
          activeUrls.add(u);
          return u;
        },
        revokeObjectUrl: (u) => activeUrls.delete(u),
      },
    });

    assert.equal(fetchCalls, 1);
    assert.equal(artifact.reusedExistingOriginal, false);
    assert.equal(artifact.widthPx, 100);
    assert.equal(artifact.heightPx, 50);
    assert.equal(artifact.mimeType, 'image/png');
    assert.equal(artifact.attribution.filename, 'lokmat_mumbai-city_2026-12-21_page-02_clip.png');

    // Verify exact cropped pixels are 100% Top-Right Green (20, 200, 40, 255)!
    const croppedPng = decodeRgbaPng(Buffer.from(await artifact.blob.arrayBuffer()));
    assert.equal(croppedPng.width, 100);
    assert.equal(croppedPng.height, 50);
    for (let i = 0; i < croppedPng.rgba.length; i += 4) {
      assert.equal(croppedPng.rgba[i], 20);
      assert.equal(croppedPng.rgba[i + 1], 200);
      assert.equal(croppedPng.rgba[i + 2], 40);
      assert.equal(croppedPng.rgba[i + 3], 255);
    }

    // Verify URL builder/cleanup consistency with viewer helper
    assert.ok(viewer.buildPageViewerIdentityKey(ED_A, PAGE_1, SHA_ORIG));
    assert.equal(activeUrls.size, 1);
  });

  it('reuses already-loaded original image element with zero duplicate download when viewing Original', async () => {
    const origVp = makeViewport({
      representation: 'original',
      imageSha256: SHA_ORIG,
      deliveredWidthPx: 200,
      deliveredHeightPx: 100,
      naturalWidthPx: 200,
      naturalHeightPx: 100,
      originalWidthPx: 200,
      originalHeightPx: 100,
      displayedWidthPx: 200,
      displayedHeightPx: 100,
      imageBoundingRect: { x: 0, y: 0, width: 200, height: 100 },
    });
    const prep = clipping.validateAndPrepareClipping({
      selectionRect: { x: 0, y: 50, width: 100, height: 50 },
      viewport: origVp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(prep.ok, true);

    let fetchCalls = 0;
    const origDoc = globalThis.document;
    globalThis.document = {
      createElement: (tag) => {
        assert.equal(tag, 'canvas');
        return {
          width: 0,
          height: 0,
          getContext: () => ({
            drawImage: (src, sx, sy, sw, sh, dx, dy, dw, dh) => {
              assert.equal(src.naturalWidth, 200);
              assert.deepEqual([sx, sy, sw, sh, dx, dy, dw, dh], [0, 50, 100, 50, 0, 0, 100, 50]);
            },
          }),
          toBlob: (cb, mime) => cb(new Blob([new Uint8Array([137, 80, 78, 71])], { type: mime })),
        };
      },
    };

    try {
      const artifact = await cropper.generateOriginalResolutionClip({
        snapshot: prep.snapshot,
        originalRect: prep.originalRect,
        displayedOriginalElement: {
          complete: true,
          naturalWidth: 200,
          naturalHeight: 100,
        },
        signal: new AbortController().signal,
        deps: {
          fetchOriginalImage: async () => {
            fetchCalls += 1;
            throw new Error('Should not fetch original twice!');
          },
          createObjectUrl: () => 'blob:reused-orig',
          revokeObjectUrl: () => {},
        },
      });
      assert.equal(fetchCalls, 0);
      assert.equal(artifact.reusedExistingOriginal, true);
      assert.equal(artifact.widthPx, 100);
      assert.equal(artifact.heightPx, 50);
    } finally {
      globalThis.document = origDoc;
    }
  });

  it('rejects original SHA/dimension mismatch and cleans up object URLs on late page change cancellation', async () => {
    const vp = makeViewport({
      originalWidthPx: 200,
      originalHeightPx: 100,
      displayedWidthPx: 100,
      displayedHeightPx: 50,
      imageBoundingRect: { x: 0, y: 0, width: 100, height: 50 },
    });
    const prep = clipping.validateAndPrepareClipping({
      selectionRect: { x: 0, y: 0, width: 50, height: 50 },
      viewport: vp,
      sourceMeta: BASE_SOURCE_META,
    });
    assert.equal(prep.ok, true);

    // 1. Version mismatch (stale original SHA)
    await assert.rejects(
      () =>
        cropper.generateOriginalResolutionClip({
          snapshot: prep.snapshot,
          originalRect: prep.originalRect,
          signal: new AbortController().signal,
          deps: {
            fetchOriginalImage: async () => ({
              blob: new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }),
              contentType: 'image/png',
              contentLength: 3,
              cacheControl: 'private, no-store',
              etag: `"${SHA_OTHER}"`,
              sha256: SHA_OTHER,
              xContentTypeOptions: 'nosniff',
              physicalPageNumber: 2,
              imageWidthPx: 200,
              imageHeightPx: 100,
              representation: 'original',
              originalSha256: SHA_OTHER,
              originalWidthPx: 200,
              originalHeightPx: 100,
              previewAvailable: true,
            }),
            createObjectUrl: () => 'blob:unused',
            revokeObjectUrl: () => {},
          },
        }),
      (err) => err instanceof cropper.ClippingGenerationError && err.clippingError.code === 'ORIGINAL_MISMATCH'
    );

    // 2. Late page switch after crop finishes -> must reject CANCELLED and revoke object URL immediately!
    let stillCurrent = true;
    const activeUrls = new Set();
    await assert.rejects(
      () =>
        cropper.generateOriginalResolutionClip({
          snapshot: prep.snapshot,
          originalRect: prep.originalRect,
          signal: new AbortController().signal,
          isStillCurrent: () => stillCurrent,
          deps: {
            fetchOriginalImage: async () => ({
              blob: new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }),
              contentType: 'image/png',
              contentLength: 3,
              cacheControl: 'private, no-store',
              etag: `"${SHA_ORIG}"`,
              sha256: SHA_ORIG,
              xContentTypeOptions: 'nosniff',
              physicalPageNumber: 2,
              imageWidthPx: 200,
              imageHeightPx: 100,
              representation: 'original',
              originalSha256: SHA_ORIG,
              originalWidthPx: 200,
              originalHeightPx: 100,
              previewAvailable: true,
            }),
            decodeAndCropBlob: async () => {
              // Simulate user switching page right before crop resolves
              stillCurrent = false;
              return new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' });
            },
            createObjectUrl: () => {
              activeUrls.add('blob:leaked-check');
              return 'blob:leaked-check';
            },
            revokeObjectUrl: (u) => activeUrls.delete(u),
          },
        }),
      (err) => err instanceof cropper.ClippingGenerationError && err.clippingError.code === 'CANCELLED'
    );
    assert.equal(activeUrls.size, 0);
  });
});
