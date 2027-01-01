/**
 * Pure manual newspaper clipping geometry, resource limits, provenance validation,
 * and sanitized source-attribution helpers (Phase 5D).
 *
 * Uses erasable-only TypeScript syntax with zero React/DOM dependencies so every
 * calculation runs identically in Next.js and Node `--test`.
 */

import type { NewspaperImageVariant } from './types';
import { mapDisplayRectToOriginalPixels } from './viewer';
import type { NewspaperClippingViewportState, PixelRect } from './viewer';

/** Minimum interactive selection side in displayed CSS pixels. */
export const CLIPPING_MIN_CSS_SIDE_PX = 16;

/** Minimum output crop side in authoritative original pixels. */
export const CLIPPING_MIN_ORIGINAL_SIDE_PX = 8;

/**
 * Maximum supported authoritative source dimensions (~63 MP broadsheets such as
 * 6250x10035 Loksatta or 7914x6319 spreads, matching render limit 12,000 px/side).
 */
export const CLIPPING_MAX_SOURCE_SIDE_PX = 12_000;
export const CLIPPING_MAX_SOURCE_PIXELS = 70_000_000;

/**
 * Conservative output crop budget (16 MP lossless RGBA ~64 MiB transient canvas).
 * Never allocates a full-page canvas.
 */
export const CLIPPING_MAX_OUTPUT_SIDE_PX = 8_000;
export const CLIPPING_MAX_OUTPUT_PIXELS = 16_000_000;

export const CLIPPING_DEFAULT_MIME_TYPE = 'image/png' as const;

export type ClippingErrorCode =
  | 'UNAVAILABLE_IMAGE'
  | 'INVALID_SELECTION'
  | 'SELECTION_TOO_SMALL'
  | 'OUT_OF_BOUNDS'
  | 'OVERSIZED_SOURCE'
  | 'OVERSIZED_SELECTION'
  | 'STALE_IDENTITY'
  | 'ORIGINAL_MISMATCH'
  | 'ORIGINAL_FETCH_FAILED'
  | 'DECODE_FAILED'
  | 'CROP_FAILED'
  | 'CANCELLED';

export interface ClippingError {
  code: ClippingErrorCode;
  message: string;
}

export interface ClippingSourceMetadata {
  publicationCode: string;
  publicationName: string;
  regionalEditionCode: string;
  publishDate: string;
  physicalPageNumber: number;
  printedPageNumber: string | null;
}

export interface ClippingProvenanceSnapshot {
  editionId: string;
  pageId: string;
  physicalPageNumber: number;
  printedPageNumber: string | null;
  publicationCode: string;
  publicationName: string;
  regionalEditionCode: string;
  publishDate: string;
  representation: NewspaperImageVariant;
  originalImageSha256: string | null;
  originalWidthPx: number;
  originalHeightPx: number;
  displayedWidthPx: number;
  displayedHeightPx: number;
  zoomScale: number;
}

export interface ClippingAttribution {
  publicationCode: string;
  publicationName: string;
  regionalEditionCode: string;
  publishDate: string;
  physicalPageNumber: number;
  printedPageNumber: string | null;
  editionId: string;
  pageId: string;
  originalImageSha256: string | null;
  originalWidthPx: number;
  originalHeightPx: number;
  cropRect: PixelRect;
  sourceRepresentationAtSelection: NewspaperImageVariant;
  reusedExistingOriginal: boolean;
  filename: string;
}

export interface NormalizedDragResult {
  rect: PixelRect;
  clamped: boolean;
}

export type ClippingValidationResult =
  | {
      ok: true;
      originalRect: PixelRect;
      snapshot: ClippingProvenanceSnapshot;
      scaleX: number;
      scaleY: number;
      clamped: boolean;
    }
  | {
      ok: false;
      error: ClippingError;
    };

/**
 * Convert raw pointer start/current CSS client coordinates into an image-local
 * rectangle clamped strictly to `[0, imageWidth] x [0, imageHeight]`.
 * Supports dragging in all four directions without double-counting scroll or DPR.
 */
export function normalizePointerDragToImageRect(input: {
  startClientX: number;
  startClientY: number;
  currentClientX: number;
  currentClientY: number;
  imageBoundingRect: PixelRect;
}): NormalizedDragResult | null {
  const { startClientX, startClientY, currentClientX, currentClientY, imageBoundingRect } = input;
  if (
    !Number.isFinite(startClientX) ||
    !Number.isFinite(startClientY) ||
    !Number.isFinite(currentClientX) ||
    !Number.isFinite(currentClientY) ||
    !Number.isFinite(imageBoundingRect.x) ||
    !Number.isFinite(imageBoundingRect.y) ||
    !Number.isFinite(imageBoundingRect.width) ||
    !Number.isFinite(imageBoundingRect.height) ||
    imageBoundingRect.width <= 0 ||
    imageBoundingRect.height <= 0
  ) {
    return null;
  }

  const rawLeft = Math.min(startClientX, currentClientX) - imageBoundingRect.x;
  const rawTop = Math.min(startClientY, currentClientY) - imageBoundingRect.y;
  const rawRight = Math.max(startClientX, currentClientX) - imageBoundingRect.x;
  const rawBottom = Math.max(startClientY, currentClientY) - imageBoundingRect.y;

  const left = Math.max(0, Math.min(imageBoundingRect.width, rawLeft));
  const top = Math.max(0, Math.min(imageBoundingRect.height, rawTop));
  const right = Math.max(0, Math.min(imageBoundingRect.width, rawRight));
  const bottom = Math.max(0, Math.min(imageBoundingRect.height, rawBottom));

  if (right <= left || bottom <= top) {
    return null;
  }

  const clamped = left !== rawLeft || top !== rawTop || right !== rawRight || bottom !== rawBottom;
  return {
    rect: {
      x: left,
      y: top,
      width: right - left,
      height: bottom - top,
    },
    clamped,
  };
}

/** Validate minimum CSS selection side length before mapping/confirmation. */
export function isCssSelectionLargeEnough(
  rect: PixelRect | null | undefined,
  minSidePx: number = CLIPPING_MIN_CSS_SIDE_PX
): boolean {
  if (!rect) {
    return false;
  }
  return (
    Number.isFinite(rect.width) &&
    Number.isFinite(rect.height) &&
    rect.width >= minSidePx &&
    rect.height >= minSidePx
  );
}

/** Create a centered accessible default rectangle inside the displayed image bounds. */
export function createCenteredDefaultSelection(
  displayedWidthPx: number,
  displayedHeightPx: number,
  minCssSidePx: number = CLIPPING_MIN_CSS_SIDE_PX
): PixelRect | null {
  if (
    !Number.isFinite(displayedWidthPx) ||
    !Number.isFinite(displayedHeightPx) ||
    displayedWidthPx < minCssSidePx ||
    displayedHeightPx < minCssSidePx
  ) {
    return null;
  }
  const width = Math.min(displayedWidthPx, Math.max(minCssSidePx, Math.round(displayedWidthPx * 0.5)));
  const height = Math.min(
    displayedHeightPx,
    Math.max(minCssSidePx, Math.round(displayedHeightPx * 0.35))
  );
  const x = Math.max(0, Math.round((displayedWidthPx - width) / 2));
  const y = Math.max(0, Math.round((displayedHeightPx - height) / 2));
  return { x, y, width, height };
}

/** Adjust or resize an image-local CSS selection via keyboard increments while staying in bounds. */
export function adjustSelectionRectByKeyboard(input: {
  rect: PixelRect;
  displayedWidthPx: number;
  displayedHeightPx: number;
  dx: number;
  dy: number;
  resize: boolean;
  minCssSidePx?: number;
}): PixelRect {
  const { rect, displayedWidthPx, displayedHeightPx, dx, dy, resize } = input;
  const minSide = Math.max(4, input.minCssSidePx ?? CLIPPING_MIN_CSS_SIDE_PX);
  const maxW = Math.max(minSide, displayedWidthPx);
  const maxH = Math.max(minSide, displayedHeightPx);

  if (resize) {
    const nextWidth = Math.max(minSide, Math.min(maxW - rect.x, rect.width + dx));
    const nextHeight = Math.max(minSide, Math.min(maxH - rect.y, rect.height + dy));
    return {
      x: rect.x,
      y: rect.y,
      width: nextWidth,
      height: nextHeight,
    };
  }

  const nextX = Math.max(0, Math.min(Math.max(0, displayedWidthPx - rect.width), rect.x + dx));
  const nextY = Math.max(0, Math.min(Math.max(0, displayedHeightPx - rect.height), rect.y + dy));
  return {
    x: nextX,
    y: nextY,
    width: rect.width,
    height: rect.height,
  };
}

/**
 * Validate displayed selection + viewport identity + resource budgets, and map
 * deterministically to exact authoritative original integer pixel coordinates.
 */
export function validateAndPrepareClipping(input: {
  selectionRect: PixelRect | null;
  coordinateSpace?: 'image' | 'client';
  viewport: NewspaperClippingViewportState | null;
  sourceMeta: ClippingSourceMetadata;
  expectedIdentity?: {
    editionId: string;
    pageId: string;
    representation?: NewspaperImageVariant;
    originalImageSha256?: string | null;
  };
  minCssSidePx?: number;
  minOriginalSidePx?: number;
  maxSourceSidePx?: number;
  maxSourcePixels?: number;
  maxOutputSidePx?: number;
  maxOutputPixels?: number;
}): ClippingValidationResult {
  const {
    selectionRect,
    viewport,
    sourceMeta,
    expectedIdentity,
    coordinateSpace = 'image',
  } = input;

  if (!viewport) {
    return {
      ok: false,
      error: {
        code: 'UNAVAILABLE_IMAGE',
        message: 'Newspaper page image is not ready for clipping.',
      },
    };
  }

  const origW = viewport.originalWidthPx ?? viewport.naturalWidthPx;
  const origH = viewport.originalHeightPx ?? viewport.naturalHeightPx;
  const dispW = viewport.imageBoundingRect?.width ?? viewport.displayedWidthPx;
  const dispH = viewport.imageBoundingRect?.height ?? viewport.displayedHeightPx;

  if (
    typeof origW !== 'number' ||
    typeof origH !== 'number' ||
    !Number.isFinite(origW) ||
    !Number.isFinite(origH) ||
    origW <= 0 ||
    origH <= 0 ||
    typeof dispW !== 'number' ||
    typeof dispH !== 'number' ||
    !Number.isFinite(dispW) ||
    !Number.isFinite(dispH) ||
    dispW <= 0 ||
    dispH <= 0
  ) {
    return {
      ok: false,
      error: {
        code: 'UNAVAILABLE_IMAGE',
        message: 'Original or displayed image dimensions are unavailable.',
      },
    };
  }

  const maxSourceSide = input.maxSourceSidePx ?? CLIPPING_MAX_SOURCE_SIDE_PX;
  const maxSourcePixels = input.maxSourcePixels ?? CLIPPING_MAX_SOURCE_PIXELS;
  if (origW > maxSourceSide || origH > maxSourceSide || origW * origH > maxSourcePixels) {
    return {
      ok: false,
      error: {
        code: 'OVERSIZED_SOURCE',
        message: `Source page (${Math.trunc(origW)}×${Math.trunc(origH)} px) exceeds safe browser clipping limits.`,
      },
    };
  }

  if (!selectionRect) {
    return {
      ok: false,
      error: {
        code: 'INVALID_SELECTION',
        message: 'Select a rectangular area on the newspaper page before creating a clip.',
      },
    };
  }

  const minCssSide = input.minCssSidePx ?? CLIPPING_MIN_CSS_SIDE_PX;
  if (!isCssSelectionLargeEnough(selectionRect, minCssSide)) {
    return {
      ok: false,
      error: {
        code: 'SELECTION_TOO_SMALL',
        message: `Selected area is too small. Drag at least ${minCssSide}×${minCssSide} pixels on screen.`,
      },
    };
  }

  const mapped = mapDisplayRectToOriginalPixels({
    selectionRect,
    viewport,
    coordinateSpace,
    expectedIdentity,
  });

  if (!mapped.ok) {
    const code: ClippingErrorCode =
      mapped.code === 'STALE_IDENTITY'
        ? 'STALE_IDENTITY'
        : mapped.code === 'OUT_OF_BOUNDS'
          ? 'OUT_OF_BOUNDS'
          : mapped.code === 'INVALID_DIMENSIONS'
            ? 'UNAVAILABLE_IMAGE'
            : 'INVALID_SELECTION';
    return {
      ok: false,
      error: { code, message: mapped.message },
    };
  }

  const minOrigSide = input.minOriginalSidePx ?? CLIPPING_MIN_ORIGINAL_SIDE_PX;
  if (mapped.originalRect.width < minOrigSide || mapped.originalRect.height < minOrigSide) {
    return {
      ok: false,
      error: {
        code: 'SELECTION_TOO_SMALL',
        message: `Mapped original selection (${mapped.originalRect.width}×${mapped.originalRect.height} px) is smaller than ${minOrigSide}×${minOrigSide} px.`,
      },
    };
  }

  const maxOutSide = input.maxOutputSidePx ?? CLIPPING_MAX_OUTPUT_SIDE_PX;
  const maxOutPixels = input.maxOutputPixels ?? CLIPPING_MAX_OUTPUT_PIXELS;
  const cropPixels = mapped.originalRect.width * mapped.originalRect.height;
  if (
    mapped.originalRect.width > maxOutSide ||
    mapped.originalRect.height > maxOutSide ||
    cropPixels > maxOutPixels
  ) {
    const mp = (cropPixels / 1_000_000).toFixed(1);
    const limitMp = (maxOutPixels / 1_000_000).toFixed(1);
    return {
      ok: false,
      error: {
        code: 'OVERSIZED_SELECTION',
        message: `Selected crop (${mapped.originalRect.width}×${mapped.originalRect.height} px, ${mp} MP) exceeds the ${limitMp} MP clipping budget. Please select a smaller region.`,
      },
    };
  }

  return {
    ok: true,
    originalRect: mapped.originalRect,
    scaleX: mapped.scaleX,
    scaleY: mapped.scaleY,
    clamped: mapped.clamped,
    snapshot: {
      editionId: viewport.editionId,
      pageId: viewport.pageId,
      physicalPageNumber: viewport.physicalPageNumber,
      printedPageNumber:
        sourceMeta.printedPageNumber && sourceMeta.printedPageNumber.trim()
          ? sourceMeta.printedPageNumber.trim()
          : null,
      publicationCode: sourceMeta.publicationCode,
      publicationName: sourceMeta.publicationName,
      regionalEditionCode: sourceMeta.regionalEditionCode,
      publishDate: sourceMeta.publishDate,
      representation: viewport.representation,
      originalImageSha256: viewport.originalImageSha256,
      originalWidthPx: Math.trunc(origW),
      originalHeightPx: Math.trunc(origH),
      displayedWidthPx: dispW,
      displayedHeightPx: dispH,
      zoomScale: viewport.zoomScale,
    },
  };
}

/** Verify an authoritative original download response against a clipping provenance snapshot. */
export function verifyOriginalResponseForSnapshot(
  snapshot: ClippingProvenanceSnapshot,
  responseMeta: {
    representation: NewspaperImageVariant;
    originalSha256: string | null;
    sha256: string | null;
    originalWidthPx: number | null;
    originalHeightPx: number | null;
    imageWidthPx: number | null;
    imageHeightPx: number | null;
  }
): { ok: true; verifiedOriginalSha256: string | null } | { ok: false; error: ClippingError } {
  if (responseMeta.representation !== 'original') {
    return {
      ok: false,
      error: {
        code: 'ORIGINAL_MISMATCH',
        message: 'Expected full-resolution original image from server before generating clipping.',
      },
    };
  }

  const respOrigSha = responseMeta.originalSha256 ?? responseMeta.sha256;
  if (
    snapshot.originalImageSha256 &&
    respOrigSha &&
    snapshot.originalImageSha256.toLowerCase() !== respOrigSha.toLowerCase()
  ) {
    return {
      ok: false,
      error: {
        code: 'ORIGINAL_MISMATCH',
        message: 'Original page image version changed since selection. Please reload and select again.',
      },
    };
  }

  const respW = responseMeta.originalWidthPx ?? responseMeta.imageWidthPx;
  const respH = responseMeta.originalHeightPx ?? responseMeta.imageHeightPx;
  if (respW !== null && respH !== null && (respW !== snapshot.originalWidthPx || respH !== snapshot.originalHeightPx)) {
    return {
      ok: false,
      error: {
        code: 'ORIGINAL_MISMATCH',
        message: `Original image dimensions (${respW}×${respH}) do not match selected page metadata (${snapshot.originalWidthPx}×${snapshot.originalHeightPx}).`,
      },
    };
  }

  return {
    ok: true,
    verifiedOriginalSha256: respOrigSha ?? snapshot.originalImageSha256,
  };
}

function sanitizeFilenameSegment(raw: string, fallback: string): string {
  const cleaned = (raw || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
  return cleaned || fallback;
}

/** Build a deterministic, path-safe download filename preserving real newspaper provenance. */
export function buildClippingFilename(input: {
  publicationCode: string;
  regionalEditionCode: string;
  publishDate: string;
  physicalPageNumber: number;
  extension?: 'png';
}): string {
  const pub = sanitizeFilenameSegment(input.publicationCode, 'newspaper');
  const edition = sanitizeFilenameSegment(input.regionalEditionCode, 'edition');
  const datePart = /^\d{4}-\d{2}-\d{2}$/.test((input.publishDate || '').trim())
    ? input.publishDate.trim()
    : 'undated';
  const pageNum = Math.max(1, Math.trunc(input.physicalPageNumber || 1));
  const paddedPage = String(pageNum).padStart(2, '0');
  const ext = input.extension ?? 'png';
  return `${pub}_${edition}_${datePart}_page-${paddedPage}_clip.${ext}`;
}

/** Assemble readable source attribution alongside the generated clipping preview. */
export function buildClippingAttribution(
  snapshot: ClippingProvenanceSnapshot,
  cropRect: PixelRect,
  options: { reusedExistingOriginal: boolean; verifiedOriginalSha256?: string | null }
): ClippingAttribution {
  return {
    publicationCode: snapshot.publicationCode,
    publicationName: snapshot.publicationName,
    regionalEditionCode: snapshot.regionalEditionCode,
    publishDate: snapshot.publishDate,
    physicalPageNumber: snapshot.physicalPageNumber,
    printedPageNumber: snapshot.printedPageNumber,
    editionId: snapshot.editionId,
    pageId: snapshot.pageId,
    originalImageSha256: options.verifiedOriginalSha256 ?? snapshot.originalImageSha256,
    originalWidthPx: snapshot.originalWidthPx,
    originalHeightPx: snapshot.originalHeightPx,
    cropRect,
    sourceRepresentationAtSelection: snapshot.representation,
    reusedExistingOriginal: options.reusedExistingOriginal,
    filename: buildClippingFilename({
      publicationCode: snapshot.publicationCode,
      regionalEditionCode: snapshot.regionalEditionCode,
      publishDate: snapshot.publishDate,
      physicalPageNumber: snapshot.physicalPageNumber,
    }),
  };
}
