'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { getPageImage, getPageText } from './client';
import { classifyNewspaperError, createRequestGuard } from './selection';
import type { NewspaperUiError } from './selection';
import type {
  NewspaperImageVariant,
  NewspaperPageMetadataDTO,
  NewspaperPageTextDTO,
} from './types';
import { chooseDefaultImageVariant } from './viewer';

export interface PageImageLoadState {
  loading: boolean;
  error: NewspaperUiError | null;
  objectUrl: string | null;
  contentType: string | null;
  contentLength: number | null;
  etag: string | null;
  sha256: string | null;
  headerWidthPx: number | null;
  headerHeightPx: number | null;
  representation: NewspaperImageVariant;
  originalSha256: string | null;
  originalWidthPx: number | null;
  originalHeightPx: number | null;
  previewAvailable: boolean;
  /** True when the image request actually returned HTTP 200 for the current page & variant. */
  loadedForPageId: string | null;
  /** True when metadata indicates no rendered image exists yet (skips doomed 404 fetch). */
  unavailableByMetadata: boolean;
}

export interface PageTextLoadState {
  loading: boolean;
  error: NewspaperUiError | null;
  data: NewspaperPageTextDTO | null;
  loadedForPageId: string | null;
}

const EMPTY_IMAGE_STATE: PageImageLoadState = {
  loading: false,
  error: null,
  objectUrl: null,
  contentType: null,
  contentLength: null,
  etag: null,
  sha256: null,
  headerWidthPx: null,
  headerHeightPx: null,
  representation: 'original',
  originalSha256: null,
  originalWidthPx: null,
  originalHeightPx: null,
  previewAvailable: false,
  loadedForPageId: null,
  unavailableByMetadata: false,
};

const EMPTY_TEXT_STATE: PageTextLoadState = {
  loading: false,
  error: null,
  data: null,
  loadedForPageId: null,
};

/**
 * Independently loads either the lightweight WebP preview (default when verified available)
 * or the authoritative full-resolution original page image — NEVER both simultaneously —
 * plus extracted OCR text JSON.
 */
export function useNewspaperPageContent(params: {
  enabled: boolean;
  editionId: string | null;
  pageId: string | null;
  pageMeta: NewspaperPageMetadataDTO | null;
}) {
  const { enabled, editionId, pageId, pageMeta } = params;
  const imageAvailableFlag = pageMeta?.image_available ?? null;
  const imageShaFlag = pageMeta?.image_sha256 ?? null;
  const previewAvailableMeta = pageMeta?.preview_available === true;
  const defaultVariant = chooseDefaultImageVariant(pageMeta);

  const curPageKey = editionId && pageId ? `${editionId}|${pageId}` : null;

  const [variantOverride, setVariantOverride] = useState<{
    key: string | null;
    variant: NewspaperImageVariant;
  }>({ key: null, variant: 'original' });

  const requestedVariant: NewspaperImageVariant =
    variantOverride.key === curPageKey ? variantOverride.variant : defaultVariant;

  const [imageState, setImageState] = useState<
    PageImageLoadState & { ownerKey: string | null; variant: NewspaperImageVariant; reloadKey: number }
  >({
    ...EMPTY_IMAGE_STATE,
    ownerKey: null,
    variant: 'original',
    reloadKey: 0,
  });
  const [textState, setTextState] = useState<
    PageTextLoadState & { ownerKey: string | null; reloadKey: number }
  >({
    ...EMPTY_TEXT_STATE,
    ownerKey: null,
    reloadKey: 0,
  });
  const [imageReloadToken, setImageReloadToken] = useState<{ key: string | null; count: number }>({
    key: null,
    count: 0,
  });
  const [textReloadToken, setTextReloadToken] = useState<{ key: string | null; count: number }>({
    key: null,
    count: 0,
  });

  const imageReloadKey = imageReloadToken.key === curPageKey ? imageReloadToken.count : 0;
  const textReloadKey = textReloadToken.key === curPageKey ? textReloadToken.count : 0;

  const guardRef = useRef(createRequestGuard());
  const activeObjectUrlRef = useRef<string | null>(null);

  const revokeUrl = useCallback((url: string | null) => {
    if (url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      URL.revokeObjectURL(url);
    }
  }, []);

  useEffect(() => {
    const guard = guardRef.current;
    return () => {
      guard.invalidate('image');
      guard.invalidate('text');
      if (activeObjectUrlRef.current) {
        revokeUrl(activeObjectUrlRef.current);
        activeObjectUrlRef.current = null;
      }
    };
  }, [revokeUrl]);

  // 1. Single-representation page image request (preview OR original, never both).
  useEffect(() => {
    if (!enabled || !editionId || !pageId || !curPageKey) {
      if (activeObjectUrlRef.current) {
        revokeUrl(activeObjectUrlRef.current);
        activeObjectUrlRef.current = null;
      }
      guardRef.current.invalidate('image');
      return;
    }

    if (imageAvailableFlag === false && imageReloadKey === 0) {
      if (activeObjectUrlRef.current) {
        revokeUrl(activeObjectUrlRef.current);
        activeObjectUrlRef.current = null;
      }
      guardRef.current.invalidate('image');
      return;
    }

    const controller = new AbortController();
    const reqId = guardRef.current.next('image');
    const requestOwnerKey = curPageKey;
    const reqVariant = requestedVariant;

    if (activeObjectUrlRef.current) {
      revokeUrl(activeObjectUrlRef.current);
      activeObjectUrlRef.current = null;
    }

    getPageImage(editionId, pageId, { signal: controller.signal, variant: reqVariant })
      .then((result) => {
        if (!guardRef.current.isCurrent('image', reqId) || controller.signal.aborted) {
          return;
        }
        const nextUrl = URL.createObjectURL(result.blob);
        if (activeObjectUrlRef.current && activeObjectUrlRef.current !== nextUrl) {
          revokeUrl(activeObjectUrlRef.current);
        }
        activeObjectUrlRef.current = nextUrl;

        setImageState({
          ownerKey: requestOwnerKey,
          variant: reqVariant,
          reloadKey: imageReloadKey,
          loading: false,
          error: null,
          objectUrl: nextUrl,
          contentType: result.contentType,
          contentLength: result.contentLength,
          etag: result.etag,
          sha256: result.sha256,
          headerWidthPx: result.imageWidthPx,
          headerHeightPx: result.imageHeightPx,
          representation: result.representation,
          originalSha256: result.originalSha256 ?? imageShaFlag,
          originalWidthPx: result.originalWidthPx,
          originalHeightPx: result.originalHeightPx,
          previewAvailable: result.previewAvailable || previewAvailableMeta,
          loadedForPageId: pageId,
          unavailableByMetadata: false,
        });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('image', reqId) || controller.signal.aborted) {
          return;
        }
        const uiError = classifyNewspaperError(err);
        if (uiError.kind === 'aborted') {
          return;
        }
        setImageState({
          ...EMPTY_IMAGE_STATE,
          ownerKey: requestOwnerKey,
          variant: reqVariant,
          reloadKey: imageReloadKey,
          loading: false,
          error: uiError,
          representation: reqVariant,
          originalSha256: imageShaFlag,
          previewAvailable: previewAvailableMeta,
          loadedForPageId: pageId,
        });
      });

    return () => {
      controller.abort();
    };
  }, [
    enabled,
    editionId,
    pageId,
    curPageKey,
    requestedVariant,
    imageAvailableFlag,
    imageShaFlag,
    previewAvailableMeta,
    imageReloadKey,
    revokeUrl,
  ]);

  // 2. Independent extracted OCR text request.
  useEffect(() => {
    if (!enabled || !editionId || !pageId || !curPageKey) {
      guardRef.current.invalidate('text');
      return;
    }

    const controller = new AbortController();
    const reqId = guardRef.current.next('text');
    const requestOwnerKey = curPageKey;

    getPageText(editionId, pageId, { signal: controller.signal })
      .then((dto) => {
        if (!guardRef.current.isCurrent('text', reqId) || controller.signal.aborted) {
          return;
        }
        setTextState({
          ownerKey: requestOwnerKey,
          reloadKey: textReloadKey,
          loading: false,
          error: null,
          data: dto,
          loadedForPageId: pageId,
        });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('text', reqId) || controller.signal.aborted) {
          return;
        }
        const uiError = classifyNewspaperError(err);
        if (uiError.kind === 'aborted') {
          return;
        }
        setTextState({
          ownerKey: requestOwnerKey,
          reloadKey: textReloadKey,
          loading: false,
          error: uiError,
          data: null,
          loadedForPageId: pageId,
        });
      });

    return () => {
      controller.abort();
    };
  }, [enabled, editionId, pageId, curPageKey, textReloadKey]);

  const switchVariant = useCallback(
    (variant: NewspaperImageVariant) => {
      if (!curPageKey) {
        return;
      }
      setVariantOverride({ key: curPageKey, variant });
    },
    [curPageKey]
  );

  const retryImage = useCallback(() => {
    setImageReloadToken((prev) => ({
      key: curPageKey,
      count: prev.key === curPageKey ? prev.count + 1 : 1,
    }));
  }, [curPageKey]);

  const retryText = useCallback(() => {
    setTextReloadToken((prev) => ({
      key: curPageKey,
      count: prev.key === curPageKey ? prev.count + 1 : 1,
    }));
  }, [curPageKey]);

  const derivedImageState: PageImageLoadState =
    !enabled || !editionId || !pageId || !curPageKey
      ? EMPTY_IMAGE_STATE
      : imageAvailableFlag === false && imageReloadKey === 0
        ? {
            ...EMPTY_IMAGE_STATE,
            unavailableByMetadata: true,
            representation: requestedVariant,
            originalSha256: imageShaFlag,
            previewAvailable: previewAvailableMeta,
            loadedForPageId: pageId,
          }
        : imageState.ownerKey === curPageKey &&
            imageState.variant === requestedVariant &&
            imageState.loadedForPageId === pageId &&
            imageState.reloadKey === imageReloadKey
          ? imageState
          : {
              ...EMPTY_IMAGE_STATE,
              loading: true,
              representation: requestedVariant,
              originalSha256: imageShaFlag,
              previewAvailable: previewAvailableMeta,
            };

  const derivedTextState: PageTextLoadState =
    !enabled || !editionId || !pageId || !curPageKey
      ? EMPTY_TEXT_STATE
      : textState.ownerKey === curPageKey &&
          textState.loadedForPageId === pageId &&
          textState.reloadKey === textReloadKey
        ? textState
        : { ...EMPTY_TEXT_STATE, loading: true };

  return {
    imageState: derivedImageState,
    textState: derivedTextState,
    requestedVariant,
    switchVariant,
    retryImage,
    retryText,
  };
}
