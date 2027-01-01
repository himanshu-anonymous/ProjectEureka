/**
 * Pure viewer calculations, dimension verification, OCR text state classification,
 * safe plain-text highlighting, and Phase 5D clipping viewport contract (Phase 5C).
 *
 * Uses erasable-only TypeScript syntax with zero React/DOM dependencies so every
 * helper runs identically in Next.js and Node `--test`.
 */

import type {
  NewspaperImageVariant,
  NewspaperPageMetadataDTO,
  NewspaperPageTextDTO,
} from './types';
import type { NewspaperUiError } from './selection';

export const VIEWER_MIN_ZOOM = 0.25;
export const VIEWER_MAX_ZOOM = 4.0;
export const VIEWER_ZOOM_STEP = 0.25;
export const VIEWER_DEFAULT_ZOOM = 1.0;

/**
 * Upper bound on rendered CSS pixel side to prevent excessive browser compositor
 * textures or runaway zoom dimensions on 6250x10035+ broadsheets.
 */
export const VIEWER_MAX_RENDERED_SIDE_PX = 16_000;

export type ViewerZoomMode = 'fit-width' | 'fit-page' | 'custom';

export type ViewerImageDimensionStatus =
  | 'match'
  | 'mismatch'
  | 'header_only'
  | 'decoded_only'
  | 'unavailable';

export interface ViewerImageDimensionCheck {
  status: ViewerImageDimensionStatus;
  naturalWidthPx: number | null;
  naturalHeightPx: number | null;
  headerWidthPx: number | null;
  headerHeightPx: number | null;
  decodedWidthPx: number | null;
  decodedHeightPx: number | null;
}

export interface DisplayedImageSize {
  widthPx: number;
  heightPx: number;
  effectiveScale: number;
}

export type NewspaperTextAvailabilityKind =
  | 'loading'
  | 'available'
  | 'native_pdf'
  | 'mock_hidden'
  | 'ocr_processing'
  | 'ocr_pending'
  | 'ocr_failed'
  | 'unavailable'
  | 'unauthenticated'
  | 'forbidden'
  | 'error';

export interface HighlightSegment {
  text: string;
  matched: boolean;
}

/**
 * Clean viewport/identity contract preserved for Phase 5D manual rectangular clipping.
 * Does NOT implement cropping, export, or clipping storage in Phase 5C.
 */
export interface NewspaperClippingViewportState {
  editionId: string;
  pageId: string;
  physicalPageNumber: number;
  representation: NewspaperImageVariant;
  /** Version/checksum identity of the authoritative original page image. */
  originalImageSha256: string | null;
  /** Version/checksum identity of the currently delivered representation (preview or original). */
  imageSha256: string | null;
  originalWidthPx: number | null;
  originalHeightPx: number | null;
  deliveredWidthPx: number | null;
  deliveredHeightPx: number | null;
  naturalWidthPx: number | null;
  naturalHeightPx: number | null;
  displayedWidthPx: number | null;
  displayedHeightPx: number | null;
  zoomScale: number;
  zoomMode: ViewerZoomMode;
  scrollLeft: number;
  scrollTop: number;
  imageBoundingRect: {
    x: number;
    y: number;
    width: number;
    height: number;
  } | null;
}

export interface PixelRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export type CoordinateMappingFailureCode =
  | 'INVALID_RECT'
  | 'INVALID_DIMENSIONS'
  | 'STALE_IDENTITY'
  | 'OUT_OF_BOUNDS';

export type CoordinateMappingResult =
  | {
      ok: true;
      originalRect: PixelRect;
      scaleX: number;
      scaleY: number;
      clamped: boolean;
      representation: NewspaperImageVariant;
    }
  | {
      ok: false;
      code: CoordinateMappingFailureCode;
      message: string;
    };

/**
 * Choose default representation strictly from metadata:
 * loads lightweight preview when verified present, otherwise preserves original access.
 */
export function chooseDefaultImageVariant(
  pageMeta: NewspaperPageMetadataDTO | null | undefined
): NewspaperImageVariant {
  return pageMeta?.preview_available === true ? 'preview' : 'original';
}

/**
 * Pure Phase 5D coordinate mapper converting a user-selected rectangle into exact
 * original-resolution integer pixel coordinates.
 *
 * Coordinate-space invariants:
 * - When `coordinateSpace === 'client'`, both `selectionRect` and `viewport.imageBoundingRect`
 *   are CSS client coordinates (`getBoundingClientRect()`). Scroll offsets and DPR MUST NOT be
 *   applied again (they are already baked into client bounding rects).
 * - Uses independent `scaleX = originalWidthPx / rect.width` and
 *   `scaleY = originalHeightPx / rect.height` so preview rounding and CSS dimension caps
 *   stay accurate across portrait broadsheets and landscape double-page spreads.
 * - Rejects stale `(editionId, pageId, representation, originalImageSha256)` selections.
 */
export function mapDisplayRectToOriginalPixels(input: {
  selectionRect: PixelRect;
  viewport: NewspaperClippingViewportState;
  coordinateSpace?: 'client' | 'image';
  expectedIdentity?: {
    editionId: string;
    pageId: string;
    representation?: NewspaperImageVariant;
    originalImageSha256?: string | null;
  };
}): CoordinateMappingResult {
  const { selectionRect, viewport, expectedIdentity } = input;
  const space = input.coordinateSpace ?? 'client';

  if (expectedIdentity) {
    const repMismatch =
      expectedIdentity.representation !== undefined &&
      expectedIdentity.representation !== viewport.representation;
    const shaMismatch =
      expectedIdentity.originalImageSha256 !== undefined &&
      expectedIdentity.originalImageSha256 !== viewport.originalImageSha256;
    if (
      expectedIdentity.editionId !== viewport.editionId ||
      expectedIdentity.pageId !== viewport.pageId ||
      repMismatch ||
      shaMismatch
    ) {
      return {
        ok: false,
        code: 'STALE_IDENTITY',
        message: 'Selection identity does not match the active page image representation.',
      };
    }
  }

  const origW = viewport.originalWidthPx ?? viewport.naturalWidthPx;
  const origH = viewport.originalHeightPx ?? viewport.naturalHeightPx;
  if (!isPositiveFinite(origW) || !isPositiveFinite(origH)) {
    return {
      ok: false,
      code: 'INVALID_DIMENSIONS',
      message: 'Original image dimensions are unavailable.',
    };
  }

  const imgRect =
    space === 'client'
      ? viewport.imageBoundingRect
      : viewport.imageBoundingRect
        ? { x: 0, y: 0, width: viewport.imageBoundingRect.width, height: viewport.imageBoundingRect.height }
        : isPositiveFinite(viewport.displayedWidthPx) && isPositiveFinite(viewport.displayedHeightPx)
          ? { x: 0, y: 0, width: viewport.displayedWidthPx, height: viewport.displayedHeightPx }
          : null;

  if (!imgRect || !isPositiveFinite(imgRect.width) || !isPositiveFinite(imgRect.height)) {
    return {
      ok: false,
      code: 'INVALID_DIMENSIONS',
      message: 'Displayed image bounding rectangle is unavailable.',
    };
  }

  const { x, y, width, height } = selectionRect;
  if (
    !Number.isFinite(x) ||
    !Number.isFinite(y) ||
    !Number.isFinite(width) ||
    !Number.isFinite(height) ||
    width <= 0 ||
    height <= 0
  ) {
    return {
      ok: false,
      code: 'INVALID_RECT',
      message: 'Selection rectangle must have finite positive width and height.',
    };
  }

  // Convert selection bounds into image-local CSS coordinates.
  const rawLeft = x - imgRect.x;
  const rawTop = y - imgRect.y;
  const rawRight = rawLeft + width;
  const rawBottom = rawTop + height;

  const clampedLeft = Math.max(0, Math.min(imgRect.width, rawLeft));
  const clampedTop = Math.max(0, Math.min(imgRect.height, rawTop));
  const clampedRight = Math.max(0, Math.min(imgRect.width, rawRight));
  const clampedBottom = Math.max(0, Math.min(imgRect.height, rawBottom));

  if (clampedRight <= clampedLeft || clampedBottom <= clampedTop) {
    return {
      ok: false,
      code: 'OUT_OF_BOUNDS',
      message: 'Selection rectangle lies completely outside the displayed image.',
    };
  }

  const clamped =
    clampedLeft !== rawLeft ||
    clampedTop !== rawTop ||
    clampedRight !== rawRight ||
    clampedBottom !== rawBottom;

  const scaleX = origW / imgRect.width;
  const scaleY = origH / imgRect.height;

  const ox0 = Math.max(0, Math.min(Math.trunc(origW) - 1, Math.floor(clampedLeft * scaleX)));
  const oy0 = Math.max(0, Math.min(Math.trunc(origH) - 1, Math.floor(clampedTop * scaleY)));
  const ox1 = Math.max(ox0 + 1, Math.min(Math.trunc(origW), Math.ceil(clampedRight * scaleX)));
  const oy1 = Math.max(oy0 + 1, Math.min(Math.trunc(origH), Math.ceil(clampedBottom * scaleY)));

  return {
    ok: true,
    originalRect: {
      x: ox0,
      y: oy0,
      width: ox1 - ox0,
      height: oy1 - oy0,
    },
    scaleX: Math.round(scaleX * 10000) / 10000,
    scaleY: Math.round(scaleY * 10000) / 10000,
    clamped,
    representation: viewport.representation,
  };
}

function isPositiveFinite(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

/** Clamp numeric zoom scale to supported bounds rounded to 2 decimal places. */
export function clampZoomScale(scale: number): number {
  if (!Number.isFinite(scale) || scale <= 0) {
    return VIEWER_DEFAULT_ZOOM;
  }
  const clamped = Math.max(VIEWER_MIN_ZOOM, Math.min(VIEWER_MAX_ZOOM, scale));
  return Math.round(clamped * 100) / 100;
}

/** Compute effective scale relative to the original natural image pixel dimensions. */
export function computeZoomScale(params: {
  mode: ViewerZoomMode;
  naturalWidthPx: number | null;
  naturalHeightPx: number | null;
  containerWidthPx: number;
  containerHeightPx: number;
  customZoom: number;
  paddingPx?: number;
}): number {
  const padding = Math.max(0, params.paddingPx ?? 24);
  const availW = Math.max(120, params.containerWidthPx - padding);
  const availH = Math.max(160, params.containerHeightPx - padding);

  if (params.mode === 'custom') {
    return clampZoomScale(params.customZoom);
  }
  if (!isPositiveFinite(params.naturalWidthPx) || !isPositiveFinite(params.naturalHeightPx)) {
    return VIEWER_DEFAULT_ZOOM;
  }

  const widthScale = availW / params.naturalWidthPx;
  const heightScale = availH / params.naturalHeightPx;
  const raw = params.mode === 'fit-page' ? Math.min(widthScale, heightScale) : widthScale;

  // Allow fit-width/fit-page scales below 0.25 for very wide broadsheets (e.g. 7914px spread inside 700px pane).
  if (!Number.isFinite(raw) || raw <= 0) {
    return VIEWER_DEFAULT_ZOOM;
  }
  return Math.max(0.05, Math.min(VIEWER_MAX_ZOOM, Math.round(raw * 1000) / 1000));
}

/** Step zoom relative to current effective scale (`in`, `out`, or `reset`). */
export function stepZoomScale(
  currentScale: number,
  direction: 'in' | 'out' | 'reset',
  step: number = VIEWER_ZOOM_STEP
): number {
  if (direction === 'reset') {
    return VIEWER_DEFAULT_ZOOM;
  }
  const base = Number.isFinite(currentScale) && currentScale > 0 ? currentScale : VIEWER_DEFAULT_ZOOM;
  if (direction === 'in') {
    // Allow stepping smoothly upward from fit-width scales below 25%.
    const next = base < VIEWER_MIN_ZOOM ? Math.min(VIEWER_MIN_ZOOM, base * 1.5) : base + step;
    return clampZoomScale(Math.max(VIEWER_MIN_ZOOM, next));
  }
  const next = base - step;
  return clampZoomScale(Math.max(VIEWER_MIN_ZOOM, next));
}

/** Compute aspect-ratio-preserving displayed CSS dimensions bounded safely. */
export function computeDisplayedDimensions(
  naturalWidthPx: number | null,
  naturalHeightPx: number | null,
  scale: number
): DisplayedImageSize | null {
  if (!isPositiveFinite(naturalWidthPx) || !isPositiveFinite(naturalHeightPx)) {
    return null;
  }
  const safeScale = Number.isFinite(scale) && scale > 0 ? scale : VIEWER_DEFAULT_ZOOM;
  const maxSide = Math.max(naturalWidthPx, naturalHeightPx);
  const cappedScale =
    maxSide * safeScale > VIEWER_MAX_RENDERED_SIDE_PX
      ? VIEWER_MAX_RENDERED_SIDE_PX / maxSide
      : safeScale;

  return {
    widthPx: Math.max(1, Math.round(naturalWidthPx * cappedScale)),
    heightPx: Math.max(1, Math.round(naturalHeightPx * cappedScale)),
    effectiveScale: Math.round(cappedScale * 1000) / 1000,
  };
}

/** Format effective zoom ratio as a human-readable percentage label. */
export function formatZoomPercent(scale: number): string {
  if (!Number.isFinite(scale) || scale <= 0) {
    return '100%';
  }
  return `${Math.round(scale * 100)}%`;
}

/** Estimate single uncompressed RGBA decoded pixel buffer size in MiB (diagnostic only). */
export function estimateDecodedMemoryMiB(
  widthPx: number | null,
  heightPx: number | null
): number | null {
  if (!isPositiveFinite(widthPx) || !isPositiveFinite(heightPx)) {
    return null;
  }
  const bytes = widthPx * heightPx * 4;
  return Math.round((bytes / (1024 * 1024)) * 10) / 10;
}

/** Compare backend image response headers against actual browser-decoded natural dimensions. */
export function deriveDimensionCheck(
  headerWidthPx: number | null | undefined,
  headerHeightPx: number | null | undefined,
  decodedWidthPx: number | null | undefined,
  decodedHeightPx: number | null | undefined
): ViewerImageDimensionCheck {
  const hw = isPositiveFinite(headerWidthPx) ? Math.trunc(headerWidthPx) : null;
  const hh = isPositiveFinite(headerHeightPx) ? Math.trunc(headerHeightPx) : null;
  const dw = isPositiveFinite(decodedWidthPx) ? Math.trunc(decodedWidthPx) : null;
  const dh = isPositiveFinite(decodedHeightPx) ? Math.trunc(decodedHeightPx) : null;

  const hasHeader = hw !== null && hh !== null;
  const hasDecoded = dw !== null && dh !== null;

  let status: ViewerImageDimensionStatus = 'unavailable';
  if (hasHeader && hasDecoded) {
    status = hw === dw && hh === dh ? 'match' : 'mismatch';
  } else if (hasHeader) {
    status = 'header_only';
  } else if (hasDecoded) {
    status = 'decoded_only';
  }

  return {
    status,
    naturalWidthPx: dw ?? hw,
    naturalHeightPx: dh ?? hh,
    headerWidthPx: hw,
    headerHeightPx: hh,
    decodedWidthPx: dw,
    decodedHeightPx: dh,
  };
}

/** Unique versioned identity string binding edition, physical page UUID, and asset checksum. */
export function buildPageViewerIdentityKey(
  editionId: string | null,
  pageId: string | null,
  imageSha256: string | null
): string | null {
  if (!editionId || !pageId) {
    return null;
  }
  return `${editionId}|${pageId}|${imageSha256 ?? 'no-sha'}`;
}

/**
 * Classify OCR/extracted-text availability strictly independently of page image state.
 * Distinguishes native PDF text, hidden mock extractions, pending/processing/failed states,
 * auth denials, and transient request errors without conflating them.
 */
export function classifyTextAvailability(params: {
  pageMeta: NewspaperPageMetadataDTO | null;
  textDto: NewspaperPageTextDTO | null;
  textError: NewspaperUiError | null;
  textLoading: boolean;
}): NewspaperTextAvailabilityKind {
  if (params.textLoading) {
    return 'loading';
  }
  if (params.textError) {
    if (params.textError.kind === 'unauthenticated') {
      return 'unauthenticated';
    }
    if (params.textError.kind === 'forbidden') {
      return 'forbidden';
    }
    return 'error';
  }

  const dto = params.textDto;
  const meta = params.pageMeta;

  if (dto && dto.ocr_text_available && typeof dto.ocr_text === 'string' && dto.ocr_text.trim().length > 0) {
    if (dto.extraction_method?.toUpperCase() === 'PDF_TEXT') {
      return 'native_pdf';
    }
    return 'available';
  }

  // Backend `/text` hides mock extractions (`include_mock=false`) and sets `is_mock=false` on text DTO,
  // whereas page metadata still carries `is_mock=true`. Detect accurately for clear officer messaging.
  if (meta?.is_mock && (!dto || !dto.ocr_text_available)) {
    return 'mock_hidden';
  }

  const rawStatus = (dto?.status ?? meta?.status ?? '').toUpperCase();
  if (rawStatus === 'PROCESSING') {
    return 'ocr_processing';
  }
  if (rawStatus === 'PENDING' || rawStatus === 'QUEUED' || rawStatus === 'RETRY_ELIGIBLE' || rawStatus === 'REMOTE_PENDING') {
    return 'ocr_pending';
  }
  if (rawStatus === 'FAILED') {
    return 'ocr_failed';
  }
  return 'unavailable';
}

/**
 * Split plain OCR text into safe React segments highlighting exact NFC-normalized query matches.
 * Never outputs HTML and never uses user input as a RegExp (zero XSS / ReDoS risk).
 */
export function splitTextForHighlight(
  text: string,
  query: string | null | undefined,
  maxMatches: number = 200
): HighlightSegment[] {
  if (!text) {
    return [];
  }
  const normalizedQuery = typeof query === 'string' ? query.normalize('NFC').trim() : '';
  if (!normalizedQuery) {
    return [{ text, matched: false }];
  }

  const normText = text.normalize('NFC');
  const lowerText = normText.toLocaleLowerCase();
  const lowerQuery = normalizedQuery.toLocaleLowerCase();

  // Only perform index-safe slicing when case-folding preserves code-unit lengths.
  if (lowerText.length !== normText.length || lowerQuery.length !== normalizedQuery.length) {
    return [{ text: normText, matched: false }];
  }

  const segments: HighlightSegment[] = [];
  let cursor = 0;
  let matchCount = 0;
  const qLen = lowerQuery.length;

  while (cursor < normText.length && matchCount < maxMatches) {
    const idx = lowerText.indexOf(lowerQuery, cursor);
    if (idx === -1) {
      break;
    }
    if (idx > cursor) {
      segments.push({ text: normText.slice(cursor, idx), matched: false });
    }
    segments.push({ text: normText.slice(idx, idx + qLen), matched: true });
    cursor = idx + qLen;
    matchCount += 1;
  }

  if (cursor < normText.length) {
    segments.push({ text: normText.slice(cursor), matched: false });
  }
  return segments.length > 0 ? segments : [{ text: normText, matched: false }];
}
