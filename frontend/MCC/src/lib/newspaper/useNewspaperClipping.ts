'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ClippingGenerationError,
  generateOriginalResolutionClip,
} from './clipCropper';
import type { GeneratedClippingArtifact } from './clipCropper';
import {
  CLIPPING_MIN_CSS_SIDE_PX,
  adjustSelectionRectByKeyboard,
  createCenteredDefaultSelection,
  validateAndPrepareClipping,
} from './clipping';
import type { ClippingError, ClippingSourceMetadata } from './clipping';
import type { NewspaperClippingViewportState, PixelRect } from './viewer';

export type NewspaperClipMode = 'idle' | 'selecting' | 'generating' | 'preview';

interface ClipState {
  identityKey: string | null;
  geomKey: string;
  mode: NewspaperClipMode;
  selectionRect: PixelRect | null;
  clipError: ClippingError | null;
  geometryResetNotice: boolean;
  artifact: GeneratedClippingArtifact | null;
}

const INITIAL_CLIP_STATE: ClipState = {
  identityKey: null,
  geomKey: '',
  mode: 'idle',
  selectionRect: null,
  clipError: null,
  geometryResetNotice: false,
  artifact: null,
};

export function useNewspaperClipping(params: {
  canClip: boolean;
  viewport: NewspaperClippingViewportState | null;
  getFreshViewport?: () => NewspaperClippingViewportState | null;
  getDisplayedImageElement?: () => HTMLImageElement | null;
  sourceMeta: ClippingSourceMetadata;
}) {
  const { canClip, viewport, getFreshViewport, getDisplayedImageElement, sourceMeta } = params;

  const editionId = viewport?.editionId ?? null;
  const pageId = viewport?.pageId ?? null;
  const originalImageSha256 = viewport?.originalImageSha256 ?? null;
  const zoomScale = viewport?.zoomScale ?? 1;
  const zoomMode = viewport?.zoomMode ?? 'fit-width';
  const representation = viewport?.representation ?? 'original';

  const currentIdentityKey =
    editionId && pageId ? `${editionId}|${pageId}|${originalImageSha256 ?? 'none'}` : null;
  const currentGeomKey = `${zoomMode}|${zoomScale}|${representation}`;

  const [state, setState] = useState<ClipState>(INITIAL_CLIP_STATE);

  const activeArtifactUrlRef = useRef<string | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const generationSeqRef = useRef<number>(0);
  const activeIdentityKeyRef = useRef<string | null>(currentIdentityKey);

  const revokeArtifactUrl = useCallback((url: string | null) => {
    if (url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      URL.revokeObjectURL(url);
    }
  }, []);

  const abortInFlight = useCallback(() => {
    generationSeqRef.current += 1;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
  }, []);

  // Derive active state synchronously from current page identity and geometry so
  // switching pages/editions or clearing image availability leaves zero stale state.
  const identityMatches = Boolean(
    canClip && currentIdentityKey && state.identityKey === currentIdentityKey
  );
  const geomMatches = state.geomKey === currentGeomKey;

  const effectiveMode: NewspaperClipMode = identityMatches ? state.mode : 'idle';
  const selectionClearedByGeom =
    identityMatches && effectiveMode === 'selecting' && !geomMatches && state.selectionRect !== null;

  const effectiveSelectionRect: PixelRect | null =
    identityMatches && (effectiveMode !== 'selecting' || geomMatches) ? state.selectionRect : null;
  const effectiveClipError: ClippingError | null = identityMatches ? state.clipError : null;
  const effectiveGeometryResetNotice =
    identityMatches && (state.geometryResetNotice || selectionClearedByGeom);
  const effectiveArtifact: GeneratedClippingArtifact | null = identityMatches
    ? state.artifact
    : null;

  // External resource lifecycle synchronization (refs, AbortController, blob URLs only).
  useEffect(() => {
    activeIdentityKeyRef.current = currentIdentityKey;
    if (!canClip || !currentIdentityKey) {
      abortInFlight();
      if (activeArtifactUrlRef.current) {
        revokeArtifactUrl(activeArtifactUrlRef.current);
        activeArtifactUrlRef.current = null;
      }
      return;
    }
    return () => {
      abortInFlight();
      if (activeArtifactUrlRef.current) {
        revokeArtifactUrl(activeArtifactUrlRef.current);
        activeArtifactUrlRef.current = null;
      }
    };
  }, [canClip, currentIdentityKey, abortInFlight, revokeArtifactUrl]);

  const liveValidation = useMemo(() => {
    if (!canClip || !viewport || !effectiveSelectionRect) {
      return null;
    }
    return validateAndPrepareClipping({
      selectionRect: effectiveSelectionRect,
      coordinateSpace: 'image',
      viewport,
      sourceMeta,
    });
  }, [canClip, viewport, effectiveSelectionRect, sourceMeta]);

  const enterClipMode = useCallback(() => {
    if (!canClip || !currentIdentityKey) {
      return;
    }
    abortInFlight();
    if (activeArtifactUrlRef.current) {
      revokeArtifactUrl(activeArtifactUrlRef.current);
      activeArtifactUrlRef.current = null;
    }
    setState({
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      mode: 'selecting',
      selectionRect: null,
      clipError: null,
      geometryResetNotice: false,
      artifact: null,
    });
  }, [canClip, currentIdentityKey, currentGeomKey, abortInFlight, revokeArtifactUrl]);

  const cancelClipMode = useCallback(() => {
    abortInFlight();
    if (activeArtifactUrlRef.current) {
      revokeArtifactUrl(activeArtifactUrlRef.current);
      activeArtifactUrlRef.current = null;
    }
    setState({
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      mode: 'idle',
      selectionRect: null,
      clipError: null,
      geometryResetNotice: false,
      artifact: null,
    });
  }, [currentIdentityKey, currentGeomKey, abortInFlight, revokeArtifactUrl]);

  const clearSelection = useCallback(() => {
    setState((prev) => ({
      ...prev,
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      selectionRect: null,
      clipError: null,
      geometryResetNotice: false,
    }));
  }, [currentIdentityKey, currentGeomKey]);

  const updateSelection = useCallback(
    (rect: PixelRect | null) => {
      setState((prev) => ({
        ...prev,
        identityKey: currentIdentityKey,
        geomKey: currentGeomKey,
        mode: prev.identityKey === currentIdentityKey ? prev.mode : 'selecting',
        selectionRect: rect,
        clipError: null,
        geometryResetNotice: false,
      }));
    },
    [currentIdentityKey, currentGeomKey]
  );

  const initKeyboardSelection = useCallback(() => {
    const fresh = getFreshViewport ? getFreshViewport() : viewport;
    const w = fresh?.imageBoundingRect?.width ?? fresh?.displayedWidthPx ?? 0;
    const h = fresh?.imageBoundingRect?.height ?? fresh?.displayedHeightPx ?? 0;
    const preset = createCenteredDefaultSelection(w, h, CLIPPING_MIN_CSS_SIDE_PX);
    if (!preset) {
      setState((prev) => ({
        ...prev,
        identityKey: currentIdentityKey,
        geomKey: currentGeomKey,
        clipError: {
          code: 'UNAVAILABLE_IMAGE',
          message: 'Displayed page image area is too small or unavailable for selection.',
        },
      }));
      return;
    }
    setState((prev) => ({
      ...prev,
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      selectionRect: preset,
      clipError: null,
      geometryResetNotice: false,
    }));
  }, [getFreshViewport, viewport, currentIdentityKey, currentGeomKey]);

  const nudgeSelection = useCallback(
    (dx: number, dy: number, resize: boolean) => {
      const fresh = getFreshViewport ? getFreshViewport() : viewport;
      const w = fresh?.imageBoundingRect?.width ?? fresh?.displayedWidthPx ?? 0;
      const h = fresh?.imageBoundingRect?.height ?? fresh?.displayedHeightPx ?? 0;
      if (w <= 0 || h <= 0) {
        return;
      }
      setState((prev) => {
        const prevRect =
          prev.identityKey === currentIdentityKey && prev.geomKey === currentGeomKey
            ? prev.selectionRect
            : null;
        const nextRect = !prevRect
          ? createCenteredDefaultSelection(w, h, CLIPPING_MIN_CSS_SIDE_PX)
          : adjustSelectionRectByKeyboard({
              rect: prevRect,
              displayedWidthPx: w,
              displayedHeightPx: h,
              dx,
              dy,
              resize,
              minCssSidePx: CLIPPING_MIN_CSS_SIDE_PX,
            });
        return {
          ...prev,
          identityKey: currentIdentityKey,
          geomKey: currentGeomKey,
          selectionRect: nextRect,
          clipError: null,
          geometryResetNotice: false,
        };
      });
    },
    [getFreshViewport, viewport, currentIdentityKey, currentGeomKey]
  );

  const createClip = useCallback(async () => {
    if (!canClip || !currentIdentityKey || effectiveMode === 'generating') {
      return;
    }
    const freshViewport = getFreshViewport ? getFreshViewport() : viewport;
    const expectedIdentity = freshViewport
      ? {
          editionId: freshViewport.editionId,
          pageId: freshViewport.pageId,
          representation: freshViewport.representation,
          originalImageSha256: freshViewport.originalImageSha256,
        }
      : undefined;

    const validation = validateAndPrepareClipping({
      selectionRect: effectiveSelectionRect,
      coordinateSpace: 'image',
      viewport: freshViewport,
      sourceMeta,
      expectedIdentity,
    });

    if (!validation.ok) {
      setState((prev) => ({
        ...prev,
        identityKey: currentIdentityKey,
        geomKey: currentGeomKey,
        clipError: validation.error,
      }));
      return;
    }

    abortInFlight();
    if (activeArtifactUrlRef.current) {
      revokeArtifactUrl(activeArtifactUrlRef.current);
      activeArtifactUrlRef.current = null;
    }

    const controller = new AbortController();
    abortControllerRef.current = controller;
    const seq = ++generationSeqRef.current;
    const capturedIdentityKey = currentIdentityKey;

    setState((prev) => ({
      ...prev,
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      mode: 'generating',
      clipError: null,
      geometryResetNotice: false,
      artifact: null,
    }));

    try {
      const generated = await generateOriginalResolutionClip({
        snapshot: validation.snapshot,
        originalRect: validation.originalRect,
        displayedOriginalElement: getDisplayedImageElement ? getDisplayedImageElement() : null,
        signal: controller.signal,
        isStillCurrent: () =>
          generationSeqRef.current === seq &&
          activeIdentityKeyRef.current === capturedIdentityKey,
      });

      if (generationSeqRef.current !== seq || activeIdentityKeyRef.current !== capturedIdentityKey) {
        revokeArtifactUrl(generated.objectUrl);
        return;
      }

      activeArtifactUrlRef.current = generated.objectUrl;
      setState((prev) => ({
        ...prev,
        identityKey: capturedIdentityKey,
        geomKey: currentGeomKey,
        mode: 'preview',
        artifact: generated,
        clipError: null,
      }));
    } catch (err) {
      if (generationSeqRef.current !== seq || activeIdentityKeyRef.current !== capturedIdentityKey) {
        return;
      }
      if (err instanceof ClippingGenerationError && err.clippingError.code === 'CANCELLED') {
        setState((prev) => ({
          ...prev,
          identityKey: capturedIdentityKey,
          geomKey: currentGeomKey,
          mode: 'selecting',
        }));
        return;
      }
      const nextErr: ClippingError =
        err instanceof ClippingGenerationError
          ? err.clippingError
          : {
              code: 'CROP_FAILED',
              message:
                err instanceof Error ? err.message : 'Unable to generate newspaper clipping.',
            };
      setState((prev) => ({
        ...prev,
        identityKey: capturedIdentityKey,
        geomKey: currentGeomKey,
        mode: 'selecting',
        clipError: nextErr,
      }));
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
    }
  }, [
    canClip,
    currentIdentityKey,
    currentGeomKey,
    effectiveMode,
    effectiveSelectionRect,
    getFreshViewport,
    viewport,
    sourceMeta,
    abortInFlight,
    getDisplayedImageElement,
    revokeArtifactUrl,
  ]);

  const returnToSelection = useCallback(() => {
    if (activeArtifactUrlRef.current) {
      revokeArtifactUrl(activeArtifactUrlRef.current);
      activeArtifactUrlRef.current = null;
    }
    setState((prev) => ({
      ...prev,
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      mode: 'selecting',
      artifact: null,
      clipError: null,
    }));
  }, [currentIdentityKey, currentGeomKey, revokeArtifactUrl]);

  const closePreview = useCallback(() => {
    if (activeArtifactUrlRef.current) {
      revokeArtifactUrl(activeArtifactUrlRef.current);
      activeArtifactUrlRef.current = null;
    }
    setState({
      identityKey: currentIdentityKey,
      geomKey: currentGeomKey,
      mode: 'idle',
      selectionRect: null,
      clipError: null,
      geometryResetNotice: false,
      artifact: null,
    });
  }, [currentIdentityKey, currentGeomKey, revokeArtifactUrl]);

  return {
    mode: effectiveMode,
    selectionRect: effectiveSelectionRect,
    clipError: effectiveClipError,
    geometryResetNotice: effectiveGeometryResetNotice,
    liveValidation,
    artifact: effectiveArtifact,
    enterClipMode,
    cancelClipMode,
    clearSelection,
    updateSelection,
    initKeyboardSelection,
    nudgeSelection,
    createClip,
    returnToSelection,
    closePreview,
  };
}
