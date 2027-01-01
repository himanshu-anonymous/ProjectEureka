/**
 * Bounded browser-side crop generation extracting pixels strictly from the
 * authoritative original image (reusing an already-loaded original when present,
 * or fetching the original on demand only after explicit user confirmation).
 */

import { getPageImage } from './client';
import {
  CLIPPING_DEFAULT_MIME_TYPE,
  buildClippingAttribution,
  verifyOriginalResponseForSnapshot,
} from './clipping';
import type {
  ClippingAttribution,
  ClippingError,
  ClippingProvenanceSnapshot,
} from './clipping';
import { classifyNewspaperError } from './selection';
import type { NewspaperPageImageResult } from './types';
import type { PixelRect } from './viewer';

export interface GeneratedClippingArtifact {
  blob: Blob;
  objectUrl: string;
  mimeType: string;
  byteLength: number;
  widthPx: number;
  heightPx: number;
  reusedExistingOriginal: boolean;
  attribution: ClippingAttribution;
}

export class ClippingGenerationError extends Error {
  readonly clippingError: ClippingError;

  constructor(error: ClippingError) {
    super(error.message);
    this.name = 'ClippingGenerationError';
    this.clippingError = error;
  }
}

export interface ClippingCropDependencies {
  fetchOriginalImage?: (
    editionId: string,
    pageId: string,
    signal: AbortSignal
  ) => Promise<NewspaperPageImageResult>;
  decodeAndCropBlob?: (
    blob: Blob,
    rect: PixelRect,
    expectedSourceWidth: number,
    expectedSourceHeight: number,
    signal: AbortSignal
  ) => Promise<Blob>;
  createObjectUrl?: (blob: Blob) => string;
  revokeObjectUrl?: (url: string) => void;
}

function defaultCropDrawableToPngBlob(
  source: CanvasImageSource,
  sourceWidth: number,
  sourceHeight: number,
  rect: PixelRect,
  expectedSourceWidth: number,
  expectedSourceHeight: number
): Promise<Blob> {
  if (sourceWidth !== expectedSourceWidth || sourceHeight !== expectedSourceHeight) {
    return Promise.reject(
      new ClippingGenerationError({
        code: 'ORIGINAL_MISMATCH',
        message: `Decoded original dimensions (${sourceWidth}×${sourceHeight}) differ from selected page (${expectedSourceWidth}×${expectedSourceHeight}).`,
      })
    );
  }

  if (typeof document === 'undefined') {
    return Promise.reject(
      new ClippingGenerationError({
        code: 'CROP_FAILED',
        message: 'Canvas crop rendering is unavailable in this environment.',
      })
    );
  }

  const canvas = document.createElement('canvas');
  canvas.width = rect.width;
  canvas.height = rect.height;
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    canvas.width = 0;
    canvas.height = 0;
    return Promise.reject(
      new ClippingGenerationError({
        code: 'CROP_FAILED',
        message: 'Could not initialize a 2D crop canvas.',
      })
    );
  }

  try {
    // Draw strictly the mapped original source slice into the crop-sized canvas.
    ctx.drawImage(
      source,
      rect.x,
      rect.y,
      rect.width,
      rect.height,
      0,
      0,
      rect.width,
      rect.height
    );
  } catch (err) {
    canvas.width = 0;
    canvas.height = 0;
    return Promise.reject(
      new ClippingGenerationError({
        code: 'CROP_FAILED',
        message: err instanceof Error ? err.message : 'Failed to extract selected pixels.',
      })
    );
  }

  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(
      (outBlob) => {
        // Release transient canvas backing store immediately after export.
        canvas.width = 0;
        canvas.height = 0;
        if (!outBlob || outBlob.size === 0) {
          reject(
            new ClippingGenerationError({
              code: 'CROP_FAILED',
              message: 'Generated clipping image was empty.',
            })
          );
          return;
        }
        resolve(outBlob);
      },
      CLIPPING_DEFAULT_MIME_TYPE
    );
  });
}

async function defaultDecodeAndCropBlob(
  blob: Blob,
  rect: PixelRect,
  expectedSourceWidth: number,
  expectedSourceHeight: number,
  signal: AbortSignal
): Promise<Blob> {
  if (signal.aborted) {
    throw new ClippingGenerationError({ code: 'CANCELLED', message: 'Clipping cancelled.' });
  }

  if (typeof URL === 'undefined' || typeof Image === 'undefined') {
    throw new ClippingGenerationError({
      code: 'DECODE_FAILED',
      message: 'Browser image decoding APIs are unavailable.',
    });
  }

  const tmpUrl = URL.createObjectURL(blob);
  const img = new Image();
  try {
    await new Promise<void>((resolve, reject) => {
      const onAbort = () => {
        reject(new ClippingGenerationError({ code: 'CANCELLED', message: 'Clipping cancelled.' }));
      };
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener('abort', onAbort, { once: true });
      img.onload = () => {
        signal.removeEventListener('abort', onAbort);
        resolve();
      };
      img.onerror = () => {
        signal.removeEventListener('abort', onAbort);
        reject(
          new ClippingGenerationError({
            code: 'DECODE_FAILED',
            message: 'Could not decode the authoritative original page image.',
          })
        );
      };
      img.decoding = 'async';
      img.src = tmpUrl;
    });

    if (signal.aborted) {
      throw new ClippingGenerationError({ code: 'CANCELLED', message: 'Clipping cancelled.' });
    }

    return await defaultCropDrawableToPngBlob(
      img,
      img.naturalWidth,
      img.naturalHeight,
      rect,
      expectedSourceWidth,
      expectedSourceHeight
    );
  } finally {
    img.onload = null;
    img.onerror = null;
    img.src = '';
    URL.revokeObjectURL(tmpUrl);
  }
}

/**
 * Generate an original-resolution PNG clipping from a validated provenance snapshot.
 *
 * Resource guarantees:
 * - If the already-displayed original `<img>` element matches snapshot identity/dimensions,
 *   draws directly from it without a second network fetch or duplicate full-image decode.
 * - Otherwise fetches `?variant=original` once on demand, verifies identity/dimensions,
 *   crops into a crop-sized canvas, and immediately releases temporary source references.
 */
export async function generateOriginalResolutionClip(input: {
  snapshot: ClippingProvenanceSnapshot;
  originalRect: PixelRect;
  displayedOriginalElement?: HTMLImageElement | null;
  signal: AbortSignal;
  isStillCurrent?: () => boolean;
  deps?: ClippingCropDependencies;
}): Promise<GeneratedClippingArtifact> {
  const { snapshot, originalRect, displayedOriginalElement, signal, isStillCurrent, deps } = input;
  const createUrl =
    deps?.createObjectUrl ??
    ((b: Blob) => {
      if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
        throw new ClippingGenerationError({
          code: 'CROP_FAILED',
          message: 'Object URL creation is unavailable.',
        });
      }
      return URL.createObjectURL(b);
    });
  const revokeUrl =
    deps?.revokeObjectUrl ??
    ((u: string) => {
      if (typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
        URL.revokeObjectURL(u);
      }
    });

  const assertActive = () => {
    if (signal.aborted || (isStillCurrent && !isStillCurrent())) {
      throw new ClippingGenerationError({
        code: 'CANCELLED',
        message: 'Clipping request was cancelled because the page changed.',
      });
    }
  };

  assertActive();

  // Case 1: Reuse already-loaded & decoded original image element directly (zero extra download).
  const canReuseDisplayedOriginal =
    snapshot.representation === 'original' &&
    Boolean(displayedOriginalElement) &&
    displayedOriginalElement!.complete &&
    displayedOriginalElement!.naturalWidth === snapshot.originalWidthPx &&
    displayedOriginalElement!.naturalHeight === snapshot.originalHeightPx;

  let outBlob: Blob;
  let reusedExistingOriginal = false;
  let verifiedOriginalSha256 = snapshot.originalImageSha256;

  if (canReuseDisplayedOriginal && displayedOriginalElement) {
    reusedExistingOriginal = true;
    outBlob = await defaultCropDrawableToPngBlob(
      displayedOriginalElement,
      displayedOriginalElement.naturalWidth,
      displayedOriginalElement.naturalHeight,
      originalRect,
      snapshot.originalWidthPx,
      snapshot.originalHeightPx
    );
  } else {
    // Case 2: Fetch authoritative original on demand (e.g. user selected on Preview).
    const fetchFn =
      deps?.fetchOriginalImage ??
      ((edId: string, pId: string, sig: AbortSignal) =>
        getPageImage(edId, pId, { variant: 'original', signal: sig }));

    let originalResult: NewspaperPageImageResult;
    try {
      originalResult = await fetchFn(snapshot.editionId, snapshot.pageId, signal);
    } catch (err) {
      assertActive();
      const uiErr = classifyNewspaperError(err);
      if (uiErr.kind === 'aborted') {
        throw new ClippingGenerationError({
          code: 'CANCELLED',
          message: 'Clipping request was cancelled.',
        });
      }
      throw new ClippingGenerationError({
        code: 'ORIGINAL_FETCH_FAILED',
        message: uiErr.message || 'Unable to load the authoritative original page image for clipping.',
      });
    }

    assertActive();

    const verified = verifyOriginalResponseForSnapshot(snapshot, {
      representation: originalResult.representation,
      originalSha256: originalResult.originalSha256,
      sha256: originalResult.sha256,
      originalWidthPx: originalResult.originalWidthPx,
      originalHeightPx: originalResult.originalHeightPx,
      imageWidthPx: originalResult.imageWidthPx,
      imageHeightPx: originalResult.imageHeightPx,
    });
    if (!verified.ok) {
      throw new ClippingGenerationError(verified.error);
    }
    verifiedOriginalSha256 = verified.verifiedOriginalSha256;

    const cropFn = deps?.decodeAndCropBlob ?? defaultDecodeAndCropBlob;
    outBlob = await cropFn(
      originalResult.blob,
      originalRect,
      snapshot.originalWidthPx,
      snapshot.originalHeightPx,
      signal
    );
  }

  const outUrl = createUrl(outBlob);
  try {
    assertActive();
  } catch (err) {
    revokeUrl(outUrl);
    throw err;
  }

  const attribution = buildClippingAttribution(snapshot, originalRect, {
    reusedExistingOriginal,
    verifiedOriginalSha256,
  });

  return {
    blob: outBlob,
    objectUrl: outUrl,
    mimeType: outBlob.type || CLIPPING_DEFAULT_MIME_TYPE,
    byteLength: outBlob.size,
    widthPx: originalRect.width,
    heightPx: originalRect.height,
    reusedExistingOriginal,
    attribution,
  };
}
