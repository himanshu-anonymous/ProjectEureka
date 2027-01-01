'use client';

import React, { useEffect } from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import type { GeneratedClippingArtifact } from '@/lib/newspaper/clipCropper';
import { formatDisplayDate } from '@/lib/newspaper/selection';

interface NewspaperClipPreviewModalProps {
  language: 'en' | 'mr';
  artifact: GeneratedClippingArtifact | null;
  onAdjustSelection: () => void;
  onClose: () => void;
}

function formatByteSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export const NewspaperClipPreviewModal: React.FC<NewspaperClipPreviewModalProps> = ({
  language,
  artifact,
  onAdjustSelection,
  onClose,
}) => {
  useEffect(() => {
    if (!artifact) {
      return;
    }
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [artifact, onClose]);

  if (!artifact) {
    return null;
  }

  const { attribution } = artifact;

  const handleDownload = () => {
    if (typeof document === 'undefined') {
      return;
    }
    const link = document.createElement('a');
    link.href = artifact.objectUrl;
    link.download = attribution.filename;
    link.rel = 'noopener';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="newspaper-clip-dialog-title"
      data-testid="newspaper-clip-preview-modal"
      className="fixed inset-0 z-50 bg-slate-950/60 backdrop-blur-[1px] flex items-center justify-center p-4"
    >
      <div className="bg-white rounded-xl border border-slate-200 shadow-2xl w-full max-w-3xl max-h-[90vh] flex flex-col overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-200 bg-slate-50 flex items-center justify-between gap-2">
          <div>
            <h2 id="newspaper-clip-dialog-title" className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'मूळ-रिझोल्यूशन कात्रण पूर्वावलोकन' : 'Original-Resolution Clipping Preview'}
            </h2>
            <p className="text-[11px] text-slate-500">
              {attribution.reusedExistingOriginal
                ? language === 'mr'
                  ? 'आधीपासून लोड केलेल्या मूळ प्रतीतून थेट तयार केले.'
                  : 'Extracted directly from the loaded original image (no duplicate fetch).'
                : language === 'mr'
                  ? 'पूर्वावलोकनावर निवड केलेल्या भागातून मूळ प्रतीद्वारे तयार केले.'
                  : 'Extracted from the authoritative original image on demand.'}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={language === 'mr' ? 'बंद करा' : 'Close clipping preview'}
            className="h-8 w-8 rounded-lg flex items-center justify-center text-slate-500 hover:text-slate-900 hover:bg-slate-200/70 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
          >
            <MaterialIcon name="close" size="sm" />
          </button>
        </div>

        <div className="p-4 overflow-y-auto grid grid-cols-1 md:grid-cols-[minmax(0,1.4fr)_minmax(240px,1fr)] gap-4 items-start">
          <div className="bg-slate-100 rounded-lg border border-slate-200 p-3 flex items-center justify-center min-h-[240px] max-h-[55vh] overflow-auto">
            {/* eslint-disable-next-line @next/next/no-img-element -- temporary local object URL from canvas crop */}
            <img
              src={artifact.objectUrl}
              alt={`${attribution.publicationName} page ${attribution.physicalPageNumber} clipping`}
              data-testid="newspaper-clip-preview-image"
              className="max-w-full max-h-[50vh] object-contain bg-white shadow border border-slate-300"
            />
          </div>

          <aside className="bg-slate-50 rounded-lg border border-slate-200 p-3 space-y-2.5 text-xs">
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
              {language === 'mr' ? 'स्रोत तपशील' : 'Source Attribution'}
            </h3>
            <dl className="space-y-1.5 text-xs">
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'वृत्तपत्र' : 'Publication'}</dt>
                <dd className="font-semibold text-slate-900 text-right">{attribution.publicationName}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'आवृत्ती' : 'Edition'}</dt>
                <dd className="font-medium text-slate-800 text-right">{attribution.regionalEditionCode}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'दिनांक' : 'Date'}</dt>
                <dd className="font-medium text-slate-800 text-right">
                  {formatDisplayDate(attribution.publishDate, language)}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'पृष्ठ' : 'Physical Page'}</dt>
                <dd className="font-medium text-slate-800 text-right">
                  {attribution.physicalPageNumber}
                  {attribution.printedPageNumber ? ` (Printed ${attribution.printedPageNumber})` : ''}
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'कात्रण आकार' : 'Crop Size'}</dt>
                <dd className="font-mono font-semibold text-slate-900 text-right" data-testid="newspaper-clip-dimensions">
                  {artifact.widthPx}×{artifact.heightPx} px
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'मूळ प्रतिमा' : 'Source Page'}</dt>
                <dd className="font-mono text-slate-700 text-right">
                  {attribution.originalWidthPx}×{attribution.originalHeightPx} px
                </dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-slate-500">{language === 'mr' ? 'फाईल आकार' : 'Export PNG'}</dt>
                <dd className="font-mono text-slate-700 text-right">{formatByteSize(artifact.byteLength)}</dd>
              </div>
              {attribution.originalImageSha256 && (
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500">SHA-256</dt>
                  <dd className="font-mono text-[11px] text-slate-700 text-right">
                    {attribution.originalImageSha256.slice(0, 12)}…
                  </dd>
                </div>
              )}
              <div className="pt-1 border-t border-slate-200">
                <dt className="text-[11px] text-slate-500 mb-0.5">
                  {language === 'mr' ? 'फाईल नाव' : 'Download Filename'}
                </dt>
                <dd
                  data-testid="newspaper-clip-filename"
                  className="font-mono text-[11px] text-slate-800 break-all bg-white border border-slate-200 rounded px-1.5 py-1"
                >
                  {attribution.filename}
                </dd>
              </div>
            </dl>
          </aside>
        </div>

        <div className="px-4 py-3 border-t border-slate-200 bg-slate-50 flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            onClick={onAdjustSelection}
            className="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-800 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
          >
            {language === 'mr' ? 'निवड बदला' : 'Adjust Selection'}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="h-8 px-3 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-700 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
          >
            {language === 'mr' ? 'बंद करा' : 'Close'}
          </button>
          <button
            type="button"
            onClick={handleDownload}
            data-testid="newspaper-clip-download-btn"
            className="h-8 px-3.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
          >
            <MaterialIcon name="download" size="sm" />
            <span>{language === 'mr' ? 'कात्रण डाउनलोड करा' : 'Download Clipping'}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
