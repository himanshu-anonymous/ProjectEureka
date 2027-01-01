'use client';

import React, { useRef, useState } from 'react';
import {
  CLIPPING_MIN_CSS_SIDE_PX,
  normalizePointerDragToImageRect,
} from '@/lib/newspaper/clipping';
import type { ClippingValidationResult } from '@/lib/newspaper/clipping';
import type { PixelRect } from '@/lib/newspaper/viewer';

interface NewspaperClipOverlayProps {
  language: 'en' | 'mr';
  active: boolean;
  disabled: boolean;
  selectionRect: PixelRect | null;
  liveValidation: ClippingValidationResult | null;
  onChangeSelection: (rect: PixelRect | null) => void;
  onNudgeSelection: (dx: number, dy: number, resize: boolean) => void;
  onConfirmSelection: () => void;
  onCancel: () => void;
}

export const NewspaperClipOverlay: React.FC<NewspaperClipOverlayProps> = ({
  language,
  active,
  disabled,
  selectionRect,
  liveValidation,
  onChangeSelection,
  onNudgeSelection,
  onConfirmSelection,
  onCancel,
}) => {
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const dragOriginRef = useRef<{ clientX: number; clientY: number } | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [dragTooSmallHint, setDragTooSmallHint] = useState(false);

  if (!active) {
    return null;
  }

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (disabled || (event.pointerType === 'mouse' && event.button !== 0)) {
      return;
    }
    const el = overlayRef.current;
    if (!el) {
      return;
    }
    event.preventDefault();
    el.focus();
    if (typeof el.setPointerCapture === 'function') {
      try {
        el.setPointerCapture(event.pointerId);
      } catch {
        // Ignore capture failures on synthetic test events.
      }
    }
    dragOriginRef.current = { clientX: event.clientX, clientY: event.clientY };
    setIsDragging(true);
    setDragTooSmallHint(false);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const origin = dragOriginRef.current;
    const el = overlayRef.current;
    if (!isDragging || !origin || !el) {
      return;
    }
    event.preventDefault();
    const box = el.getBoundingClientRect();
    const res = normalizePointerDragToImageRect({
      startClientX: origin.clientX,
      startClientY: origin.clientY,
      currentClientX: event.clientX,
      currentClientY: event.clientY,
      imageBoundingRect: { x: box.x, y: box.y, width: box.width, height: box.height },
    });
    if (res) {
      onChangeSelection(res.rect);
    }
  };

  const finishDrag = (event: React.PointerEvent<HTMLDivElement>) => {
    const origin = dragOriginRef.current;
    const el = overlayRef.current;
    if (!isDragging || !origin) {
      return;
    }
    dragOriginRef.current = null;
    setIsDragging(false);

    if (el && typeof el.releasePointerCapture === 'function') {
      try {
        if (el.hasPointerCapture(event.pointerId)) {
          el.releasePointerCapture(event.pointerId);
        }
      } catch {
        // Ignore release errors.
      }
    }

    if (!el) {
      return;
    }
    const box = el.getBoundingClientRect();
    const res = normalizePointerDragToImageRect({
      startClientX: origin.clientX,
      startClientY: origin.clientY,
      currentClientX: event.clientX,
      currentClientY: event.clientY,
      imageBoundingRect: { x: box.x, y: box.y, width: box.width, height: box.height },
    });

    if (
      !res ||
      res.rect.width < CLIPPING_MIN_CSS_SIDE_PX ||
      res.rect.height < CLIPPING_MIN_CSS_SIDE_PX
    ) {
      onChangeSelection(null);
      setDragTooSmallHint(true);
      return;
    }

    setDragTooSmallHint(false);
    onChangeSelection(res.rect);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      onCancel();
      return;
    }
    if (disabled) {
      return;
    }
    if (event.key === 'Enter' && selectionRect) {
      event.preventDefault();
      event.stopPropagation();
      onConfirmSelection();
      return;
    }
    const step = event.ctrlKey || event.metaKey ? 24 : 8;
    const resize = event.shiftKey;
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      event.stopPropagation();
      onNudgeSelection(-step, 0, resize);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      event.stopPropagation();
      onNudgeSelection(step, 0, resize);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopPropagation();
      onNudgeSelection(0, -step, resize);
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      event.stopPropagation();
      onNudgeSelection(0, step, resize);
    }
  };

  const dimsBadgeText = (() => {
    if (!selectionRect) {
      return null;
    }
    if (liveValidation?.ok) {
      return `${liveValidation.originalRect.width}×${liveValidation.originalRect.height} px`;
    }
    if (liveValidation && !liveValidation.ok) {
      return language === 'mr' ? 'अवैध आकार' : liveValidation.error.code.replace(/_/g, ' ');
    }
    return `${Math.round(selectionRect.width)}×${Math.round(selectionRect.height)} px`;
  })();

  const isInvalidLive = liveValidation !== null && !liveValidation.ok;

  return (
    <div
      ref={overlayRef}
      role="application"
      tabIndex={0}
      aria-label={
        language === 'mr'
          ? 'कात्रण निवड क्षेत्र. आयत काढण्यासाठी ड्रॅग करा, किंवा हलवण्यासाठी बाण कळा आणि आकार बदलण्यासाठी Shift+बाण कळा वापरा.'
          : 'Newspaper clipping selection area. Drag to select a rectangle, use Arrow keys to move, Shift+Arrow to resize, Enter to create clip, Escape to cancel.'
      }
      data-testid="newspaper-clip-overlay"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onKeyDown={handleKeyDown}
      className={`absolute inset-0 z-10 touch-none select-none focus:outline-none focus:ring-2 focus:ring-amber-500 ${
        disabled ? 'cursor-wait' : 'cursor-crosshair'
      } ${selectionRect ? 'bg-slate-900/20' : 'bg-slate-900/15'}`}
    >
      {selectionRect && (
        <div
          data-testid="newspaper-clip-selection-box"
          style={{
            left: `${selectionRect.x}px`,
            top: `${selectionRect.y}px`,
            width: `${selectionRect.width}px`,
            height: `${selectionRect.height}px`,
          }}
          className={`absolute border-2 shadow-[0_0_0_9999px_rgba(15,23,42,0.28)] pointer-events-none ${
            isInvalidLive
              ? 'border-red-500 bg-red-500/10'
              : 'border-amber-400 bg-amber-300/10'
          }`}
        >
          {dimsBadgeText && (
            <span
              className={`absolute -top-6 left-0 px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold whitespace-nowrap shadow ${
                isInvalidLive
                  ? 'bg-red-600 text-white'
                  : 'bg-slate-900 text-amber-200'
              }`}
            >
              {dimsBadgeText}
            </span>
          )}
        </div>
      )}

      {!selectionRect && dragTooSmallHint && (
        <div className="pointer-events-none absolute top-3 left-1/2 -translate-x-1/2 bg-slate-900/90 text-amber-200 text-[11px] font-medium px-2.5 py-1 rounded shadow">
          {language === 'mr'
            ? `कृपया किमान ${CLIPPING_MIN_CSS_SIDE_PX}×${CLIPPING_MIN_CSS_SIDE_PX} पिक्सेल मोठा भाग निवडा.`
            : `Drag a slightly larger region (at least ${CLIPPING_MIN_CSS_SIDE_PX}×${CLIPPING_MIN_CSS_SIDE_PX} px).`}
        </div>
      )}
    </div>
  );
};
