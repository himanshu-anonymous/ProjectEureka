'use client';

import React, { useEffect, useMemo, useState } from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import { formatDisplayDate } from '@/lib/newspaper/selection';
import type { NewspaperPageHandoff } from '@/lib/newspaper/selection';
import type { PageTextLoadState } from '@/lib/newspaper/useNewspaperPageContent';
import type { NewspaperPageMetadataDTO } from '@/lib/newspaper/types';
import { classifyTextAvailability, splitTextForHighlight } from '@/lib/newspaper/viewer';

interface NewspaperTextPanelProps {
  language: 'en' | 'mr';
  handoff: NewspaperPageHandoff;
  pageMeta: NewspaperPageMetadataDTO | null;
  textState: PageTextLoadState;
  highlightQuery?: string | null;
  onRetryText: () => void;
}

function getSourceBadge(
  language: 'en' | 'mr',
  kind: 'available' | 'native_pdf',
  extractionMethod: string | null | undefined,
  ocrEngine: string | null | undefined
): string {
  if (kind === 'native_pdf') {
    return language === 'mr' ? 'मूळ PDF मजकूर' : 'Native PDF Text';
  }
  const engineLabel = ocrEngine?.trim() || extractionMethod?.trim();
  if (engineLabel) {
    return language === 'mr' ? `स्वयंचलित मजकूर (${engineLabel})` : `Automated OCR (${engineLabel})`;
  }
  return language === 'mr' ? 'स्वयंचलित मजकूर' : 'Automated OCR';
}

export const NewspaperTextPanel: React.FC<NewspaperTextPanelProps> = React.memo(
  function NewspaperTextPanel({
    language,
    handoff,
    pageMeta,
    textState,
    highlightQuery,
    onRetryText,
  }) {
    const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle');

    useEffect(() => {
      if (copyStatus === 'idle') {
        return;
      }
      const timer = setTimeout(() => setCopyStatus('idle'), 2500);
      return () => clearTimeout(timer);
    }, [copyStatus]);

    const availability = useMemo(
      () =>
        classifyTextAvailability({
          pageMeta,
          textDto: textState.data,
          textError: textState.error,
          textLoading: textState.loading,
        }),
      [pageMeta, textState.data, textState.error, textState.loading]
    );

    const extractedText =
      (availability === 'available' || availability === 'native_pdf') && textState.data?.ocr_text
        ? textState.data.ocr_text
        : '';

    const segments = useMemo(
      () => (extractedText ? splitTextForHighlight(extractedText, highlightQuery) : []),
      [extractedText, highlightQuery]
    );

    const hasHighlight = segments.some((s) => s.matched);

    const handleCopy = async () => {
      if (!extractedText) {
        return;
      }
      try {
        if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
          throw new Error('Clipboard API unavailable');
        }
        await navigator.clipboard.writeText(extractedText);
        setCopyStatus('copied');
      } catch {
        setCopyStatus('failed');
      }
    };

    const showUnverifiedDisclaimer =
      (availability === 'available' || availability === 'native_pdf') &&
      textState.data?.accuracy_verified !== true;

    return (
      <section
        aria-label={language === 'mr' ? 'काढलेला वृत्तपत्र मजकूर' : 'Extracted newspaper text'}
        className="bg-white rounded-xl border border-slate-200 shadow-2xs flex flex-col min-w-0 overflow-hidden"
      >
        {/* Header & Provenance */}
        <div className="px-3.5 py-2.5 border-b border-slate-200 bg-slate-50 flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0 space-y-0.5">
            <h2 className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
              <MaterialIcon name="description" size="xs" className="text-slate-700 shrink-0" />
              <span>{language === 'mr' ? 'पृष्ठ मजकूर' : 'Extracted Page Text'}</span>
            </h2>
            <p className="text-[11px] text-slate-600 truncate">
              {handoff.publicationName} • {handoff.regionalEditionCode} •{' '}
              {formatDisplayDate(handoff.publishDate, language)} •{' '}
              {language === 'mr'
                ? `पृष्ठ ${handoff.physicalPageNumber}`
                : `Page ${handoff.physicalPageNumber}`}
              {handoff.printedPageNumber
                ? ` (${language === 'mr' ? 'छापील' : 'Printed'} ${handoff.printedPageNumber})`
                : ''}
            </p>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {(availability === 'available' || availability === 'native_pdf') && (
              <>
                <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-blue-50 text-blue-800 border border-blue-200 whitespace-nowrap">
                  {getSourceBadge(
                    language,
                    availability,
                    textState.data?.extraction_method,
                    textState.data?.ocr_engine
                  )}
                </span>
                <button
                  type="button"
                  onClick={handleCopy}
                  className="h-7 px-2 rounded-md text-[11px] font-semibold bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 flex items-center gap-1 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
                >
                  <MaterialIcon
                    name={copyStatus === 'copied' ? 'check' : 'description'}
                    size="xs"
                  />
                  <span>
                    {copyStatus === 'copied'
                      ? language === 'mr'
                        ? 'कॉपी झाले'
                        : 'Copied'
                      : copyStatus === 'failed'
                        ? language === 'mr'
                          ? 'अयशस्वी'
                          : 'Copy Failed'
                        : language === 'mr'
                          ? 'कॉपी करा'
                          : 'Copy'}
                  </span>
                </button>
              </>
            )}
          </div>
        </div>

        <span className="sr-only" aria-live="polite">
          {copyStatus === 'copied'
            ? language === 'mr'
              ? 'मजकूर क्लिपबोर्डवर कॉपी केला.'
              : 'Extracted text copied to clipboard.'
            : copyStatus === 'failed'
              ? language === 'mr'
                ? 'मजकूर कॉपी करता आला नाही.'
                : 'Unable to copy extracted text.'
              : ''}
        </span>

        {/* Disclaimer for unverified OCR / automated text */}
        {showUnverifiedDisclaimer && (
          <div className="px-3.5 py-2 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900 flex items-start gap-2">
            <MaterialIcon name="info" size="xs" className="text-amber-700 mt-0.5 shrink-0" />
            <span>
              {language === 'mr'
                ? 'स्वयंचलितपणे काढलेला मजकूर. महत्त्वाची माहिती मूळ वृत्तपत्र प्रतिमेवरून पडताळून घ्या.'
                : 'Automatically extracted text. Verify important details against the original newspaper.'}
            </span>
          </div>
        )}

        {/* Exact-match highlight indicator */}
        {hasHighlight && highlightQuery && (
          <div className="px-3.5 py-1.5 bg-yellow-50 border-b border-yellow-200 text-[11px] text-yellow-900">
            {language === 'mr'
              ? `“${highlightQuery.trim()}” साठी अचूक जुळणी ठळक केली आहे.`
              : `Highlighting exact matches for “${highlightQuery.trim()}”.`}
          </div>
        )}

        {/* Content body */}
        <div className="p-3.5 overflow-y-auto h-[62vh] min-h-[420px] max-h-[820px]">
          {availability === 'loading' && (
            <div className="space-y-2.5" aria-busy="true">
              <Skeleton className="h-4 w-3/4" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-11/12" />
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-4 w-full mt-4" />
              <Skeleton className="h-4 w-5/6" />
              <span className="sr-only">
                {language === 'mr' ? 'मजकूर लोड होत आहे...' : 'Loading extracted text...'}
              </span>
            </div>
          )}

          {(availability === 'available' || availability === 'native_pdf') && (
            <div
              lang="mr"
              className="font-sans text-[13.5px] leading-[1.75] text-slate-900 whitespace-pre-wrap break-words select-text"
            >
              {segments.map((seg, idx) =>
                seg.matched ? (
                  <mark
                    key={idx}
                    className="bg-yellow-200/90 text-slate-950 rounded px-0.5 font-medium"
                  >
                    {seg.text}
                  </mark>
                ) : (
                  <React.Fragment key={idx}>{seg.text}</React.Fragment>
                )
              )}
            </div>
          )}

          {availability === 'ocr_processing' && (
            <div className="h-full flex flex-col items-center justify-center text-center gap-2 p-6">
              <MaterialIcon name="sync" size="lg" spin className="text-amber-600" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकूर काढण्याची प्रक्रिया सुरू आहे' : 'Text Extraction in Progress'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {language === 'mr'
                  ? 'मूळ वृत्तपत्र प्रतिमा उपलब्ध असल्यास तुम्ही ती डाव्या बाजूला पाहू शकता. काही वेळाने पुन्हा तपासा.'
                  : 'You can continue reading the original page image while automated text extraction completes.'}
              </p>
              <button
                type="button"
                onClick={onRetryText}
                className="mt-1 h-8 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
              >
                {language === 'mr' ? 'स्थिती तपासा' : 'Check Status'}
              </button>
            </div>
          )}

          {availability === 'ocr_pending' && (
            <div className="h-full flex flex-col items-center justify-center text-center gap-2 p-6">
              <MaterialIcon name="schedule" size="lg" className="text-slate-400" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकूर प्रक्रियेसाठी रांगेत आहे' : 'Text Extraction Pending'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {(textState.data?.status ?? pageMeta?.status) === 'REMOTE_PENDING'
                  ? (language === 'mr' ? 'दूरस्थ GPU वर मजकूर काढण्याची प्रतीक्षा.' : 'Waiting for remote GPU text extraction.')
                  : language === 'mr'
                  ? 'या पृष्ठावरील मजकूर अद्याप काढलेला नाही. मूळ प्रतिमा स्वतंत्रपणे वाचता येते.'
                  : 'Automated text extraction has not completed for this page yet.'}
              </p>
              <button
                type="button"
                onClick={onRetryText}
                className="mt-1 h-8 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
              >
                {language === 'mr' ? 'पुन्हा तपासा' : 'Check Again'}
              </button>
            </div>
          )}

          {availability === 'ocr_failed' && (
            <div
              role="alert"
              className="h-full flex flex-col items-center justify-center text-center gap-2 p-6"
            >
              <MaterialIcon name="warning" size="lg" className="text-red-500" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकूर काढणे अयशस्वी' : 'Text Extraction Failed'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {pageMeta?.error_summary?.includes('OCR_UNAVAILABLE')
                  ? (language === 'mr'
                    ? 'PDF मधील मजकूर वापरण्यायोग्य नाही. स्थानिक OCR उपलब्ध नाही.'
                    : 'The embedded PDF text was unusable. Local OCR is unavailable.')
                  : language === 'mr'
                  ? 'या पृष्ठासाठी स्वयंचलित मजकूर उपलब्ध नाही. मूळ वृत्तपत्र प्रतिमा वाचता येत राहते.'
                  : 'Automated text extraction failed for this page. The original newspaper image remains readable if available.'}
              </p>
            </div>
          )}

          {availability === 'mock_hidden' && (
            <div className="h-full flex flex-col items-center justify-center text-center gap-2 p-6">
              <MaterialIcon name="info" size="lg" className="text-slate-400" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'चाचणी मजकूर लपविला आहे' : 'Placeholder Text Hidden'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {language === 'mr'
                  ? 'या पृष्ठावरील मजकूर नमुना/मॉक प्रक्रियेचा आहे आणि नियमित दृश्यात दाखवला जात नाही.'
                  : 'This page only has placeholder mock output, which is withheld in standard officer view.'}
              </p>
            </div>
          )}

          {availability === 'unavailable' && (
            <div className="h-full flex flex-col items-center justify-center text-center gap-2 p-6">
              <MaterialIcon name="description" size="lg" className="text-slate-400" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकूर उपलब्ध नाही' : 'Extracted Text Unavailable'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {language === 'mr'
                  ? 'या पृष्ठासाठी कोणताही काढलेला मजकूर उपलब्ध नाही.'
                  : 'No extracted text is available for this page.'}
              </p>
            </div>
          )}

          {(availability === 'unauthenticated' || availability === 'forbidden') && (
            <div
              role="alert"
              className="h-full flex flex-col items-center justify-center text-center gap-2 p-6"
            >
              <MaterialIcon name="lock" size="lg" className="text-amber-600" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकुरासाठी परवानगी नाही' : 'Text Access Restricted'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {textState.error?.message ||
                  (language === 'mr'
                    ? 'तुम्हाला हा मजकूर पाहण्याची परवानगी नाही.'
                    : 'You are not authorized to read extracted text for this page.')}
              </p>
            </div>
          )}

          {availability === 'error' && (
            <div
              role="alert"
              className="h-full flex flex-col items-center justify-center text-center gap-2 p-6"
            >
              <MaterialIcon name="warning" size="lg" className="text-red-500" />
              <h3 className="text-sm font-bold text-slate-900">
                {language === 'mr' ? 'मजकूर लोड होऊ शकला नाही' : 'Unable to Load Page Text'}
              </h3>
              <p className="text-xs text-slate-600 max-w-xs">
                {textState.error?.message ||
                  (language === 'mr'
                    ? 'कृपया काही वेळाने पुन्हा प्रयत्न करा.'
                    : 'A temporary error occurred while retrieving extracted text.')}
              </p>
              {textState.error?.canRetry !== false && (
                <button
                  type="button"
                  onClick={onRetryText}
                  className="mt-1 h-8 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold cursor-pointer"
                >
                  {language === 'mr' ? 'पुन्हा प्रयत्न करा' : 'Retry Text'}
                </button>
              )}
            </div>
          )}
        </div>
      </section>
    );
  }
);
