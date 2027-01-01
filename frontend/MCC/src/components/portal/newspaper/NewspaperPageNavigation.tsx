'use client';

import React, { useRef } from 'react';
import type { NewspaperPageMetadataDTO } from '@/lib/newspaper/types';

interface NewspaperPageNavigationProps {
  language: 'en' | 'mr';
  pages: readonly NewspaperPageMetadataDTO[];
  selectedPageId: string | null;
  expectedPageCount: number;
  editionStatus: string;
  onSelectPage: (pageId: string) => void;
}

function getStatusDotClass(status: string): string {
  switch (status.toUpperCase()) {
    case 'COMPLETED':
      return 'bg-emerald-500';
    case 'FAILED':
      return 'bg-red-500';
    case 'PROCESSING':
      return 'bg-amber-500';
    default:
      return 'bg-slate-400';
  }
}

export const NewspaperPageNavigation: React.FC<NewspaperPageNavigationProps> = ({
  language,
  pages,
  selectedPageId,
  expectedPageCount,
  editionStatus,
  onSelectPage,
}) => {
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = pages.findIndex((p) => p.page_id === selectedPageId);
  const selectedPage = selectedIndex >= 0 ? pages[selectedIndex] : null;

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (pages.length === 0) {
      return;
    }
    let nextIndex = index;
    if (event.key === 'ArrowRight') {
      nextIndex = (index + 1) % pages.length;
    } else if (event.key === 'ArrowLeft') {
      nextIndex = (index - 1 + pages.length) % pages.length;
    } else if (event.key === 'Home') {
      nextIndex = 0;
    } else if (event.key === 'End') {
      nextIndex = pages.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    const target = pages[nextIndex];
    onSelectPage(target.page_id);
    const nextEl = tabRefs.current[nextIndex];
    nextEl?.focus();
    nextEl?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  };

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-2.5 shadow-xs flex flex-col md:flex-row md:items-center justify-between gap-2">
      <div
        role="tablist"
        aria-label={language === 'mr' ? 'वृत्तपत्र पृष्ठ क्रमांक' : 'Physical newspaper pages'}
        className="flex items-center gap-1.5 overflow-x-auto pb-1 md:pb-0 min-w-0"
      >
        <span className="text-[11px] font-bold text-slate-500 uppercase tracking-wider px-2 shrink-0">
          {language === 'mr' ? 'पृष्ठ निवडा:' : 'Flip Page:'}
        </span>

        {pages.map((page, index) => {
          const isCurrent = page.page_id === selectedPageId;
          const printedLabel = page.printed_page_number ? ` (${page.printed_page_number})` : '';
          const statusTitle = `${page.status}${page.image_available ? ' • Image Ready' : ' • Image Pending'}`;

          return (
            <button
              key={page.page_id}
              ref={(el) => {
                tabRefs.current[index] = el;
              }}
              type="button"
              role="tab"
              aria-selected={isCurrent}
              tabIndex={isCurrent || (selectedIndex === -1 && index === 0) ? 0 : -1}
              onClick={() => onSelectPage(page.page_id)}
              onKeyDown={(e) => handleKeyDown(e, index)}
              title={statusTitle}
              className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all flex items-center gap-1.5 shrink-0 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900 ${
                isCurrent
                  ? 'bg-slate-900 text-white shadow-xs'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${getStatusDotClass(page.status)}`}
                aria-hidden="true"
              />
              <span className="font-mono">{page.physical_page_number}</span>
              {printedLabel && (
                <span className="text-[10px] font-normal opacity-80">{printedLabel}</span>
              )}
              {page.supplement_label && (
                <span
                  className={`text-[9px] uppercase px-1 rounded ${
                    isCurrent ? 'bg-white/20 text-white' : 'bg-slate-200 text-slate-700'
                  }`}
                >
                  {page.supplement_label}
                </span>
              )}
              {page.is_double_page_spread === true && (
                <span
                  className={`text-[9px] uppercase px-1 rounded ${
                    isCurrent ? 'bg-amber-400/30 text-amber-100' : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {language === 'mr' ? 'दुहेरी' : 'Spread'}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div className="text-[11px] font-mono text-slate-500 shrink-0 px-2 flex items-center gap-2">
        {selectedPage && (
          <span>
            {language === 'mr'
              ? `पृष्ठ ${selectedPage.physical_page_number} पैकी ${pages.length}`
              : `Page ${selectedPage.physical_page_number} of ${pages.length}`}
          </span>
        )}
        {pages.length < expectedPageCount && (
          <span className="text-amber-700 bg-amber-50 border border-amber-200 px-1.5 py-0.5 rounded text-[10px]">
            {language === 'mr'
              ? `प्रक्रिया सुरू (${pages.length}/${expectedPageCount})`
              : `${editionStatus} (${pages.length}/${expectedPageCount})`}
          </span>
        )}
      </div>
    </div>
  );
};
