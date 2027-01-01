'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { NewspaperClipOverlay } from './NewspaperClipOverlay';
import { NewspaperClipPreviewModal } from './NewspaperClipPreviewModal';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import { useNewspaperClipping } from '@/lib/newspaper/useNewspaperClipping';
import { applyImageMetadataToHandoff, formatDisplayDate } from '@/lib/newspaper/selection';
import type { NewspaperPageHandoff } from '@/lib/newspaper/selection';
import type { PageImageLoadState } from '@/lib/newspaper/useNewspaperPageContent';
import type { NewspaperImageVariant } from '@/lib/newspaper/types';
import {
  VIEWER_DEFAULT_ZOOM,
  VIEWER_MAX_ZOOM,
  VIEWER_MIN_ZOOM,
  buildPageViewerIdentityKey,
  computeDisplayedDimensions,
  computeZoomScale,
  deriveDimensionCheck,
  formatZoomPercent,
  stepZoomScale,
} from '@/lib/newspaper/viewer';
import type { NewspaperClippingViewportState, ViewerZoomMode } from '@/lib/newspaper/viewer';

interface NewspaperPageViewerProps {
  language: 'en' | 'mr';
  handoff: NewspaperPageHandoff;
  imageState: PageImageLoadState;
  onRetryImage: () => void;
  onSwitchVariant?: (variant: NewspaperImageVariant) => void;
  /** Optional Phase 5D clipping handoff callback receiving original/delivered dimensions & rect. */
  onViewportChange?: (viewport: NewspaperClippingViewportState) => void;
}

export const NewspaperPageViewer: React.FC<NewspaperPageViewerProps> = ({
  language,
  handoff,
  imageState,
  onRetryImage,
  onSwitchVariant,
  onViewportChange,
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  const [containerSize, setContainerSize] = useState<{ width: number; height: number }>({
    width: 720,
    height: 760,
  });
  const [zoomMode, setZoomMode] = useState<ViewerZoomMode>('fit-width');
  const [customZoom, setCustomZoom] = useState<number>(VIEWER_DEFAULT_ZOOM);
  const [decodedDims, setDecodedDims] = useState<{
    pageId: string;
    objectUrl: string;
    width: number;
    height: number;
  } | null>(null);
  const [decodeErrorUrl, setDecodeErrorUrl] = useState<string | null>(null);
  const [scrollPos, setScrollPos] = useState<{ left: number; top: number }>({ left: 0, top: 0 });

  const pageIdentity = buildPageViewerIdentityKey(
    handoff.editionId,
    handoff.selectedPageId,
    `${imageState.representation}:${imageState.originalSha256 ?? imageState.sha256 ?? handoff.imageSha256 ?? 'none'}`
  );

  // Measure viewport container responsively (never triggers network fetches).
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) {
      return;
    }
    const updateSize = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setContainerSize({ width: Math.round(rect.width), height: Math.round(rect.height) });
      }
    };
    updateSize();
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(updateSize);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener('resize', updateSize);
    return () => window.removeEventListener('resize', updateSize);
  }, []);

  // Reset scroll offset and zoom mode cleanly whenever the user switches to a different page.
  const prevPageIdRef = useRef<string>(handoff.selectedPageId);
  useEffect(() => {
    if (prevPageIdRef.current !== handoff.selectedPageId) {
      prevPageIdRef.current = handoff.selectedPageId;
      setZoomMode('fit-width');
      setCustomZoom(VIEWER_DEFAULT_ZOOM);
      setScrollPos({ left: 0, top: 0 });
      if (scrollRef.current) {
        scrollRef.current.scrollTop = 0;
        scrollRef.current.scrollLeft = 0;
      }
    }
  }, [handoff.selectedPageId]);

  const activeDecoded =
    decodedDims &&
    decodedDims.pageId === handoff.selectedPageId &&
    decodedDims.objectUrl === imageState.objectUrl
      ? decodedDims
      : null;

  const hasDecodeError =
    Boolean(imageState.objectUrl) && decodeErrorUrl === imageState.objectUrl;

  const dimCheck = useMemo(
    () =>
      deriveDimensionCheck(
        imageState.headerWidthPx,
        imageState.headerHeightPx,
        activeDecoded?.width,
        activeDecoded?.height
      ),
    [imageState.headerWidthPx, imageState.headerHeightPx, activeDecoded]
  );

  // Keep zoom/fit calculations anchored to authoritative original pixel dimensions when known
  // so toggling Preview <-> Original stays seamlessly framed at the same visual scale.
  const referenceWidthPx =
    imageState.originalWidthPx ?? dimCheck.naturalWidthPx;
  const referenceHeightPx =
    imageState.originalHeightPx ?? dimCheck.naturalHeightPx;

  const enrichedHandoff = useMemo(
    () =>
      applyImageMetadataToHandoff(handoff, {
        imageWidthPx: referenceWidthPx,
        imageHeightPx: referenceHeightPx,
        sha256: imageState.originalSha256 ?? imageState.sha256,
      }),
    [handoff, referenceWidthPx, referenceHeightPx, imageState.originalSha256, imageState.sha256]
  );

  const effectiveScale = useMemo(
    () =>
      computeZoomScale({
        mode: zoomMode,
        naturalWidthPx: referenceWidthPx,
        naturalHeightPx: referenceHeightPx,
        containerWidthPx: containerSize.width,
        containerHeightPx: containerSize.height,
        customZoom,
        paddingPx: 24,
      }),
    [zoomMode, referenceWidthPx, referenceHeightPx, containerSize, customZoom]
  );

  const displayedSize = useMemo(
    () =>
      computeDisplayedDimensions(
        referenceWidthPx,
        referenceHeightPx,
        effectiveScale
      ),
    [referenceWidthPx, referenceHeightPx, effectiveScale]
  );

  const activeScale = displayedSize?.effectiveScale ?? effectiveScale;

  const canClip = Boolean(
    !imageState.loading &&
      !imageState.error &&
      !imageState.unavailableByMetadata &&
      !hasDecodeError &&
      imageState.objectUrl &&
      activeDecoded &&
      referenceWidthPx &&
      referenceHeightPx
  );

  const staticClippingViewport = useMemo<NewspaperClippingViewportState | null>(() => {
    if (!canClip) {
      return null;
    }
    return {
      editionId: handoff.editionId,
      pageId: handoff.selectedPageId,
      physicalPageNumber: handoff.physicalPageNumber,
      representation: imageState.representation,
      originalImageSha256: imageState.originalSha256 ?? enrichedHandoff.imageSha256,
      imageSha256: imageState.sha256 ?? enrichedHandoff.imageSha256,
      originalWidthPx: referenceWidthPx,
      originalHeightPx: referenceHeightPx,
      deliveredWidthPx: dimCheck.naturalWidthPx,
      deliveredHeightPx: dimCheck.naturalHeightPx,
      naturalWidthPx: dimCheck.naturalWidthPx,
      naturalHeightPx: dimCheck.naturalHeightPx,
      displayedWidthPx: displayedSize?.widthPx ?? dimCheck.naturalWidthPx,
      displayedHeightPx: displayedSize?.heightPx ?? dimCheck.naturalHeightPx,
      zoomScale: activeScale,
      zoomMode,
      scrollLeft: scrollPos.left,
      scrollTop: scrollPos.top,
      imageBoundingRect: null,
    };
  }, [
    canClip,
    handoff.editionId,
    handoff.selectedPageId,
    handoff.physicalPageNumber,
    imageState.representation,
    imageState.originalSha256,
    imageState.sha256,
    enrichedHandoff.imageSha256,
    referenceWidthPx,
    referenceHeightPx,
    dimCheck.naturalWidthPx,
    dimCheck.naturalHeightPx,
    displayedSize,
    activeScale,
    zoomMode,
    scrollPos,
  ]);

  const getFreshViewport = useCallback((): NewspaperClippingViewportState | null => {
    if (!staticClippingViewport) {
      return null;
    }
    const rect = imgRef.current?.getBoundingClientRect() ?? null;
    return {
      ...staticClippingViewport,
      imageBoundingRect: rect
        ? { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
        : null,
    };
  }, [staticClippingViewport]);

  const clippingSourceMeta = useMemo(
    () => ({
      publicationCode: handoff.publicationCode,
      publicationName: handoff.publicationName,
      regionalEditionCode: handoff.regionalEditionCode,
      publishDate: handoff.publishDate,
      physicalPageNumber: handoff.physicalPageNumber,
      printedPageNumber: handoff.printedPageNumber,
    }),
    [
      handoff.publicationCode,
      handoff.publicationName,
      handoff.regionalEditionCode,
      handoff.publishDate,
      handoff.physicalPageNumber,
      handoff.printedPageNumber,
    ]
  );

  const clipping = useNewspaperClipping({
    canClip,
    viewport: staticClippingViewport,
    getFreshViewport,
    getDisplayedImageElement: useCallback(() => imgRef.current, []),
    sourceMeta: clippingSourceMeta,
  });

  // Publish Phase 5D clipping viewport contract whenever dimensions/zoom/scroll change.
  useEffect(() => {
    if (!onViewportChange) {
      return;
    }
    const rect = imgRef.current?.getBoundingClientRect() ?? null;
    onViewportChange({
      editionId: handoff.editionId,
      pageId: handoff.selectedPageId,
      physicalPageNumber: handoff.physicalPageNumber,
      representation: imageState.representation,
      originalImageSha256: imageState.originalSha256 ?? enrichedHandoff.imageSha256,
      imageSha256: imageState.sha256 ?? enrichedHandoff.imageSha256,
      originalWidthPx: referenceWidthPx,
      originalHeightPx: referenceHeightPx,
      deliveredWidthPx: dimCheck.naturalWidthPx,
      deliveredHeightPx: dimCheck.naturalHeightPx,
      naturalWidthPx: dimCheck.naturalWidthPx,
      naturalHeightPx: dimCheck.naturalHeightPx,
      displayedWidthPx: displayedSize?.widthPx ?? null,
      displayedHeightPx: displayedSize?.heightPx ?? null,
      zoomScale: activeScale,
      zoomMode,
      scrollLeft: scrollPos.left,
      scrollTop: scrollPos.top,
      imageBoundingRect: rect
        ? { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
        : null,
    });
  }, [
    onViewportChange,
    handoff.editionId,
    handoff.selectedPageId,
    handoff.physicalPageNumber,
    imageState.representation,
    imageState.originalSha256,
    imageState.sha256,
    enrichedHandoff.imageSha256,
    referenceWidthPx,
    referenceHeightPx,
    dimCheck.naturalWidthPx,
    dimCheck.naturalHeightPx,
    displayedSize,
    activeScale,
    zoomMode,
    scrollPos,
  ]);

  const handleZoomIn = useCallback(() => {
    setZoomMode('custom');
    setCustomZoom(stepZoomScale(activeScale, 'in'));
  }, [activeScale]);

  const handleZoomOut = useCallback(() => {
    setZoomMode('custom');
    setCustomZoom(stepZoomScale(activeScale, 'out'));
  }, [activeScale]);

  const handleResetZoom = useCallback(() => {
    setZoomMode('custom');
    setCustomZoom(VIEWER_DEFAULT_ZOOM);
  }, []);

  const handleFitWidth = useCallback(() => {
    setZoomMode('fit-width');
  }, []);

  const handleFitPage = useCallback(() => {
    setZoomMode('fit-page');
  }, []);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!imageState.objectUrl || hasDecodeError) {
      return;
    }
    if (event.key === '+' || event.key === '=') {
      event.preventDefault();
      handleZoomIn();
    } else if (event.key === '-') {
      event.preventDefault();
      handleZoomOut();
    } else if (event.key === '0') {
      event.preventDefault();
      handleResetZoom();
    }
  };

  const handleScroll = (event: React.UIEvent<HTMLDivElement>) => {
    const target = event.currentTarget;
    setScrollPos({ left: target.scrollLeft, top: target.scrollTop });
  };

  const handleImageLoad = (event: React.SyntheticEvent<HTMLImageElement>) => {
    const img = event.currentTarget;
    if (imageState.objectUrl && img.naturalWidth > 0 && img.naturalHeight > 0) {
      setDecodedDims({
        pageId: handoff.selectedPageId,
        objectUrl: imageState.objectUrl,
        width: img.naturalWidth,
        height: img.naturalHeight,
      });
      setDecodeErrorUrl(null);
    }
  };

  const handleImageError = () => {
    if (imageState.objectUrl) {
      setDecodeErrorUrl(imageState.objectUrl);
    }
  };

  const imageAlt =
    language === 'mr'
      ? `${handoff.publicationName} ${handoff.regionalEditionCode} ${formatDisplayDate(handoff.publishDate, 'mr')} पृष्ठ ${handoff.physicalPageNumber}`
      : `${handoff.publicationName} ${handoff.regionalEditionCode} ${formatDisplayDate(handoff.publishDate, 'en')} physical page ${handoff.physicalPageNumber}`;

  const orientationLabel = (() => {
    if (handoff.isDoublePageSpread === true) {
      return language === 'mr' ? 'दुहेरी पान' : 'Spread';
    }
    if (enrichedHandoff.imageOrientation === 'landscape') {
      return language === 'mr' ? 'आडवे पृष्ठ' : 'Landscape';
    }
    if (enrichedHandoff.imageOrientation === 'portrait') {
      return language === 'mr' ? 'उभे पृष्ठ' : 'Portrait';
    }
    if (enrichedHandoff.imageOrientation === 'square') {
      return language === 'mr' ? 'चौरस पृष्ठ' : 'Square';
    }
    return null;
  })();

  const controlsDisabled = imageState.loading || !imageState.objectUrl || hasDecodeError;

  return (
    <section
      aria-label={language === 'mr' ? 'वृत्तपत्र पृष्ठ प्रतिमा दर्शक' : 'Newspaper page image viewer'}
      data-page-identity={pageIdentity ?? undefined}
      className="bg-white rounded-xl border border-slate-200 shadow-2xs flex flex-col min-w-0 overflow-hidden"
    >
      {/* Viewer toolbar */}
      <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          <span className="text-xs font-bold text-slate-900 truncate">
            {language === 'mr'
              ? `पृष्ठ ${handoff.physicalPageNumber}`
              : `Page ${handoff.physicalPageNumber}`}
            {handoff.printedPageNumber ? (
              <span className="font-normal text-slate-500 ml-1">
                ({language === 'mr' ? 'छापील' : 'Printed'} {handoff.printedPageNumber})
              </span>
            ) : null}
          </span>
          {orientationLabel && (
            <span className="text-[10px] font-semibold uppercase tracking-wider px-1.5 py-0.5 rounded bg-slate-200/80 text-slate-700 whitespace-nowrap">
              {orientationLabel}
            </span>
          )}
          {dimCheck.naturalWidthPx && dimCheck.naturalHeightPx && (
            <span className="text-[10px] font-mono text-slate-500 whitespace-nowrap">
              {dimCheck.naturalWidthPx}×{dimCheck.naturalHeightPx} px
            </span>
          )}
          {!imageState.loading && !imageState.error && imageState.objectUrl && (
            <span
              className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border whitespace-nowrap shrink-0 ${
                imageState.representation === 'preview'
                  ? 'bg-sky-50 text-sky-800 border-sky-200'
                  : 'bg-emerald-50 text-emerald-800 border-emerald-200'
              }`}
              title={
                imageState.representation === 'preview' && referenceWidthPx && referenceHeightPx
                  ? `Preview representation (original: ${referenceWidthPx}×${referenceHeightPx} px)`
                  : 'Full-resolution original page image'
              }
            >
              {imageState.representation === 'preview'
                ? language === 'mr'
                  ? 'पूर्वावलोकन'
                  : 'Preview'
                : language === 'mr'
                  ? 'मूळ प्रत'
                  : 'Original'}
            </span>
          )}
          {onSwitchVariant &&
            imageState.previewAvailable &&
            !imageState.unavailableByMetadata &&
            !imageState.error &&
            !hasDecodeError && (
            <button
              type="button"
              disabled={imageState.loading}
              onClick={() =>
                onSwitchVariant(imageState.representation === 'preview' ? 'original' : 'preview')
              }
              className="h-6 px-2 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[10px] font-semibold text-slate-800 whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-40 focus:outline-none focus:ring-2 focus:ring-slate-900"
            >
              {imageState.representation === 'preview'
                ? language === 'mr'
                  ? 'मूळ रिझोल्यूशन पहा'
                  : 'View Original'
                : language === 'mr'
                  ? 'पूर्वावलोकन वापरा'
                  : 'Use Preview'}
            </button>
          )}
          {dimCheck.status === 'mismatch' && (
            <span
              className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 border border-amber-200"
              title="Response header dimensions differed from decoded image dimensions."
            >
              {language === 'mr' ? 'आकार तफावत' : 'Dim mismatch'}
            </span>
          )}
        </div>

        <div
          className="flex flex-wrap items-center gap-1 shrink-0"
          role="toolbar"
          aria-label={language === 'mr' ? 'झूम नियंत्रणे' : 'Zoom controls'}
        >
          <button
            type="button"
            onClick={handleFitWidth}
            disabled={controlsDisabled}
            aria-pressed={zoomMode === 'fit-width'}
            className={`h-7 px-2 rounded-md text-[11px] font-semibold border transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-40 ${
              zoomMode === 'fit-width'
                ? 'bg-slate-900 text-white border-slate-900'
                : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
            }`}
          >
            {language === 'mr' ? 'रुंदीनुसार' : 'Fit Width'}
          </button>
          <button
            type="button"
            onClick={handleFitPage}
            disabled={controlsDisabled}
            aria-pressed={zoomMode === 'fit-page'}
            className={`h-7 px-2 rounded-md text-[11px] font-semibold border transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-40 ${
              zoomMode === 'fit-page'
                ? 'bg-slate-900 text-white border-slate-900'
                : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
            }`}
          >
            {language === 'mr' ? 'संपूर्ण पान' : 'Fit Page'}
          </button>
          <div className="flex items-center border border-slate-300 rounded-md overflow-hidden bg-white">
            <button
              type="button"
              onClick={handleZoomOut}
              disabled={controlsDisabled || activeScale <= VIEWER_MIN_ZOOM}
              aria-label={language === 'mr' ? 'लहान करा' : 'Zoom out'}
              title={language === 'mr' ? 'लहान करा (-)' : 'Zoom out (-)'}
              className="h-7 w-7 flex items-center justify-center text-sm font-bold text-slate-800 hover:bg-slate-100 cursor-pointer focus:outline-none focus:ring-2 focus:ring-inset focus:ring-slate-900 disabled:opacity-40"
            >
              −
            </button>
            <span
              className="px-1.5 text-[11px] font-mono font-semibold text-slate-700 min-w-[44px] text-center select-none border-x border-slate-200"
              aria-live="polite"
            >
              {formatZoomPercent(activeScale)}
            </span>
            <button
              type="button"
              onClick={handleZoomIn}
              disabled={controlsDisabled || activeScale >= VIEWER_MAX_ZOOM}
              aria-label={language === 'mr' ? 'मोठे करा' : 'Zoom in'}
              title={language === 'mr' ? 'मोठे करा (+)' : 'Zoom in (+)'}
              className="h-7 w-7 flex items-center justify-center text-sm font-bold text-slate-800 hover:bg-slate-100 cursor-pointer focus:outline-none focus:ring-2 focus:ring-inset focus:ring-slate-900 disabled:opacity-40"
            >
              +
            </button>
          </div>
          <button
            type="button"
            onClick={handleResetZoom}
            disabled={controlsDisabled}
            aria-label={language === 'mr' ? 'मूळ आकार (100%)' : 'Reset zoom to 100%'}
            title={language === 'mr' ? 'मूळ आकार (0)' : 'Reset zoom (0)'}
            className="h-7 px-2.5 rounded-md text-[11px] font-semibold bg-white text-slate-700 border border-slate-300 hover:bg-slate-100 cursor-pointer whitespace-nowrap shrink-0 focus:outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-40"
          >
            {language === 'mr' ? 'मूळ आकार' : 'Reset'}
          </button>
          <button
            type="button"
            onClick={() =>
              clipping.mode === 'selecting' || clipping.mode === 'generating'
                ? clipping.cancelClipMode()
                : clipping.enterClipMode()
            }
            disabled={!canClip && clipping.mode === 'idle'}
            aria-pressed={clipping.mode === 'selecting' || clipping.mode === 'generating'}
            data-testid="newspaper-clip-toggle-btn"
            className={`h-7 px-2.5 rounded-md text-[11px] font-semibold border inline-flex items-center gap-1 transition-colors cursor-pointer whitespace-nowrap shrink-0 focus:outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-40 disabled:cursor-not-allowed ${
              clipping.mode === 'selecting' || clipping.mode === 'generating'
                ? 'bg-amber-600 text-white border-amber-700 hover:bg-amber-700'
                : 'bg-white text-slate-800 border-slate-300 hover:bg-slate-100'
            }`}
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              className="w-3.5 h-3.5 shrink-0"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M6 3v11h11M3 6h11v11"
              />
            </svg>
            <span>{language === 'mr' ? 'कात्रण' : 'Clip'}</span>
          </button>
        </div>
      </div>

      {/* Contextual manual clipping bar when Clip mode is active */}
      {(clipping.mode === 'selecting' || clipping.mode === 'generating') && (
        <div
          data-testid="newspaper-clip-toolbar"
          className="px-3 py-2 border-b border-amber-200 bg-amber-50/90 flex flex-wrap items-center justify-between gap-2 text-xs"
        >
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="font-semibold text-amber-950">
              {clipping.mode === 'generating'
                ? language === 'mr'
                  ? 'मूळ प्रतीवरून कात्रण तयार होत आहे...'
                  : 'Extracting original-resolution clipping...'
                : clipping.selectionRect && clipping.liveValidation?.ok
                  ? language === 'mr'
                    ? `निवडलेला भाग: ${clipping.liveValidation.originalRect.width}×${clipping.liveValidation.originalRect.height} px`
                    : `Selected region: ${clipping.liveValidation.originalRect.width}×${clipping.liveValidation.originalRect.height} px (original pixels)`
                  : language === 'mr'
                    ? 'कात्रणासाठी पृष्ठावर आयताकृती भाग ड्रॅग करून निवडा किंवा कीबोर्ड निवड वापरा.'
                    : 'Drag across the page image to select a rectangle, or use Keyboard Select.'}
            </span>
            {clipping.geometryResetNotice && (
              <span className="text-[11px] font-medium text-amber-800 bg-amber-100 px-2 py-0.5 rounded">
                {language === 'mr'
                  ? 'झूम किंवा दृश्य बदलले — कृपया पुन्हा भाग निवडा.'
                  : 'Zoom or view changed — please draw your selection again.'}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={clipping.initKeyboardSelection}
              disabled={clipping.mode === 'generating'}
              data-testid="newspaper-clip-preset-btn"
              className="h-7 px-2.5 rounded border border-amber-300 bg-white hover:bg-amber-100 text-[11px] font-semibold text-amber-950 cursor-pointer disabled:opacity-40"
            >
              {language === 'mr' ? 'कीबोर्ड निवड' : 'Keyboard Select'}
            </button>
            <button
              type="button"
              onClick={clipping.clearSelection}
              disabled={!clipping.selectionRect || clipping.mode === 'generating'}
              data-testid="newspaper-clip-clear-btn"
              className="h-7 px-2.5 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold text-slate-700 cursor-pointer disabled:opacity-40"
            >
              {language === 'mr' ? 'पुसा' : 'Clear'}
            </button>
            <button
              type="button"
              onClick={clipping.cancelClipMode}
              data-testid="newspaper-clip-cancel-btn"
              className="h-7 px-2.5 rounded border border-slate-300 bg-white hover:bg-slate-100 text-[11px] font-semibold text-slate-700 cursor-pointer"
            >
              {language === 'mr' ? 'रद्द करा' : 'Cancel'}
            </button>
            <button
              type="button"
              onClick={() => void clipping.createClip()}
              disabled={
                !clipping.selectionRect ||
                clipping.mode === 'generating' ||
                (clipping.liveValidation !== null && !clipping.liveValidation.ok)
              }
              data-testid="newspaper-clip-create-btn"
              className="h-7 px-3 rounded bg-slate-900 hover:bg-slate-800 text-white text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              <MaterialIcon name="check" size="xs" />
              <span>
                {clipping.mode === 'generating'
                  ? language === 'mr'
                    ? 'तयार होत आहे...'
                    : 'Creating...'
                  : language === 'mr'
                    ? 'कात्रण तयार करा'
                    : 'Create Clip'}
              </span>
            </button>
          </div>
        </div>
      )}

      {clipping.clipError && (
        <div
          role="alert"
          data-testid="newspaper-clip-error-banner"
          className="px-3 py-2 border-b border-red-200 bg-red-50 flex items-center justify-between gap-2 text-xs text-red-800"
        >
          <span className="font-medium">{clipping.clipError.message}</span>
          <button
            type="button"
            onClick={clipping.clearSelection}
            className="text-[11px] font-semibold underline shrink-0 cursor-pointer"
          >
            {language === 'mr' ? 'ठीक आहे' : 'Dismiss'}
          </button>
        </div>
      )}

      {/* Scrollable static image viewport */}
      <div
        ref={scrollRef}
        tabIndex={0}
        onKeyDown={handleKeyDown}
        onScroll={handleScroll}
        aria-label={
          language === 'mr'
            ? 'वृत्तपत्र प्रतिमा वाचन क्षेत्र (झूमसाठी +, -, 0 वापरा)'
            : 'Newspaper image reading viewport (use +, -, 0 keys to zoom)'
        }
        className="relative bg-slate-100/90 overflow-auto h-[62vh] min-h-[420px] max-h-[820px] p-3 focus:outline-none focus:ring-2 focus:ring-inset focus:ring-slate-900"
      >
        {imageState.loading && (
          <div className="h-full flex flex-col items-center justify-center gap-3" aria-busy="true">
            <Skeleton className="w-[82%] max-w-[520px] h-[72%] rounded-lg" />
            <span className="text-xs text-slate-500 font-medium text-center px-4">
              {imageState.representation === 'preview'
                ? language === 'mr'
                  ? 'हलकी पृष्ठ प्रतिमा लोड होत आहे...'
                  : 'Loading lightweight page preview...'
                : language === 'mr'
                  ? 'मूळ उच्च-रिझोल्यूशन पृष्ठ प्रतिमा लोड होत आहे...'
                  : 'Loading full-resolution newspaper page image...'}
            </span>
          </div>
        )}

        {!imageState.loading && imageState.unavailableByMetadata && (
          <div className="h-full flex flex-col items-center justify-center text-center p-6 gap-2">
            <MaterialIcon name="image" size="lg" className="text-slate-400" />
            <h3 className="text-sm font-bold text-slate-800">
              {language === 'mr' ? 'पृष्ठ प्रतिमा अद्याप उपलब्ध नाही' : 'Page Image Not Yet Available'}
            </h3>
            <p className="text-xs text-slate-500 max-w-sm">
              {language === 'mr'
                ? 'या पृष्ठाची मूळ प्रतिमा अद्याप तयार झालेली नाही. उपलब्ध असल्यास उजव्या बाजूला काढलेला मजकूर पाहता येईल.'
                : 'The rendered image for this page is not available yet. Extracted text remains accessible in the panel if available.'}
            </p>
            <button
              type="button"
              onClick={onRetryImage}
              className="mt-1 h-8 px-3 bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
            >
              {language === 'mr' ? 'पुन्हा तपासा' : 'Check Again'}
            </button>
          </div>
        )}

        {!imageState.loading && imageState.error && (
          <div
            role="alert"
            className="h-full flex flex-col items-center justify-center text-center p-6 gap-2"
          >
            <MaterialIcon
              name={
                imageState.error.kind === 'unauthenticated' || imageState.error.kind === 'forbidden'
                  ? 'lock'
                  : 'warning'
              }
              size="lg"
              className={
                imageState.error.kind === 'unauthenticated' || imageState.error.kind === 'forbidden'
                  ? 'text-amber-600'
                  : 'text-red-500'
              }
            />
            <h3 className="text-sm font-bold text-slate-900">
              {imageState.error.kind === 'unauthenticated' || imageState.error.kind === 'forbidden'
                ? language === 'mr'
                  ? 'प्रतिमेसाठी परवानगी नाकारली'
                  : 'Image Access Restricted'
                : imageState.error.kind === 'not_found'
                  ? language === 'mr'
                    ? 'पृष्ठ प्रतिमा उपलब्ध नाही'
                    : 'Page Image Unavailable'
                  : language === 'mr'
                    ? 'पृष्ठ प्रतिमा लोड होऊ शकली नाही'
                    : 'Unable to Load Page Image'}
            </h3>
            <p className="text-xs text-slate-600 max-w-sm">{imageState.error.message}</p>
            {(imageState.error.canRetry ||
              (onSwitchVariant &&
                imageState.representation === 'preview' &&
                imageState.error.kind !== 'unauthenticated' &&
                imageState.error.kind !== 'forbidden')) && (
              <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
                {imageState.error.canRetry && (
                  <button
                    type="button"
                    onClick={onRetryImage}
                    className="h-8 px-3 bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
                  >
                    {language === 'mr' ? 'पुन्हा प्रयत्न करा' : 'Retry Image'}
                  </button>
                )}
                {onSwitchVariant &&
                  imageState.representation === 'preview' &&
                  imageState.error.kind !== 'unauthenticated' &&
                  imageState.error.kind !== 'forbidden' && (
                    <button
                      type="button"
                      onClick={() => onSwitchVariant('original')}
                      className="h-8 px-3 bg-slate-900 hover:bg-slate-800 text-white rounded-lg text-xs font-semibold cursor-pointer"
                    >
                      {language === 'mr' ? 'मूळ प्रत उघडा' : 'Load Original'}
                    </button>
                  )}
              </div>
            )}
          </div>
        )}

        {!imageState.loading && !imageState.error && hasDecodeError && (
          <div
            role="alert"
            className="h-full flex flex-col items-center justify-center text-center p-6 gap-2"
          >
            <MaterialIcon name="warning" size="lg" className="text-red-500" />
            <h3 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'प्रतिमा वाचता आली नाही' : 'Image Decoding Failed'}
            </h3>
            <p className="text-xs text-slate-600 max-w-sm">
              {imageState.representation === 'preview'
                ? language === 'mr'
                  ? 'ब्राउझरला ही हलकी प्रतिमा वाचता आली नाही. तुम्ही मूळ प्रत उघडू शकता किंवा मजकूर वाचू शकता.'
                  : 'The browser could not decode this preview image. You can load the original image or read extracted text.'
                : language === 'mr'
                  ? 'ब्राउझरला ही प्रतिमा दाखवता आली नाही. कृपया पुन्हा प्रयत्न करा.'
                  : 'The browser could not decode this page image. You can still read extracted text if available.'}
            </p>
            <div className="mt-1 flex flex-wrap items-center justify-center gap-2">
              <button
                type="button"
                onClick={onRetryImage}
                className="h-8 px-3 bg-white hover:bg-slate-50 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
              >
                {language === 'mr' ? 'पुन्हा प्रयत्न करा' : 'Retry Image'}
              </button>
              {onSwitchVariant && imageState.representation === 'preview' && (
                <button
                  type="button"
                  onClick={() => onSwitchVariant('original')}
                  className="h-8 px-3 bg-slate-900 hover:bg-slate-800 text-white rounded-lg text-xs font-semibold cursor-pointer"
                >
                  {language === 'mr' ? 'मूळ प्रत उघडा' : 'Load Original'}
                </button>
              )}
            </div>
          </div>
        )}

        {!imageState.loading && !imageState.error && !hasDecodeError && imageState.objectUrl && (
          <div className="min-w-full w-max flex justify-center items-start">
            <div className="relative inline-block">
              {/* eslint-disable-next-line @next/next/no-img-element -- authenticated blob object URL must bypass Next.js image optimizer */}
              <img
                ref={imgRef}
                src={imageState.objectUrl}
                alt={imageAlt}
                onLoad={handleImageLoad}
                onError={handleImageError}
                draggable={false}
                style={
                  displayedSize
                    ? { width: `${displayedSize.widthPx}px`, height: `${displayedSize.heightPx}px` }
                    : { maxWidth: '100%', height: 'auto' }
                }
                className="block bg-white shadow-md border border-slate-300 select-none"
              />
              <NewspaperClipOverlay
                language={language}
                active={clipping.mode === 'selecting' || clipping.mode === 'generating'}
                disabled={clipping.mode === 'generating'}
                selectionRect={clipping.selectionRect}
                liveValidation={clipping.liveValidation}
                onChangeSelection={clipping.updateSelection}
                onNudgeSelection={clipping.nudgeSelection}
                onConfirmSelection={() => void clipping.createClip()}
                onCancel={clipping.cancelClipMode}
              />
            </div>
          </div>
        )}
      </div>

      <NewspaperClipPreviewModal
        language={language}
        artifact={clipping.mode === 'preview' ? clipping.artifact : null}
        onAdjustSelection={clipping.returnToSelection}
        onClose={clipping.closePreview}
      />
    </section>
  );
};
