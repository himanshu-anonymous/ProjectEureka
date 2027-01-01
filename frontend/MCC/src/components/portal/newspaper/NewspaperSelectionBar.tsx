'use client';

import React from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import {
  formatDisplayDate,
  getPublicationDisplayName,
} from '@/lib/newspaper/selection';
import type { RegionalEditionOption } from '@/lib/newspaper/selection';
import type { NewspaperPublicationDTO } from '@/lib/newspaper/types';

interface NewspaperSelectionBarProps {
  language: 'en' | 'mr';
  publications: readonly NewspaperPublicationDTO[];
  publicationsLoading: boolean;
  selectedPublicationCode: string | null;
  onSelectPublication: (code: string) => void;

  regionalEditions: readonly RegionalEditionOption[];
  editionsLoading: boolean;
  editionsTruncated: boolean;
  selectedEditionCode: string | null;
  onSelectEditionCode: (code: string) => void;

  availableDates: readonly string[];
  selectedPublishDate: string | null;
  dateLookupLoading: boolean;
  onSelectPublishDate: (isoDate: string | null) => void;

  onRefresh: () => void;
  refreshDisabled: boolean;
}

export const NewspaperSelectionBar: React.FC<NewspaperSelectionBarProps> = ({
  language,
  publications,
  publicationsLoading,
  selectedPublicationCode,
  onSelectPublication,
  regionalEditions,
  editionsLoading,
  editionsTruncated,
  selectedEditionCode,
  onSelectEditionCode,
  availableDates,
  selectedPublishDate,
  dateLookupLoading,
  onSelectPublishDate,
  onRefresh,
  refreshDisabled,
}) => {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-2xs space-y-3">
      <div className="flex flex-col 2xl:flex-row 2xl:items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-lg font-bold text-slate-900 flex flex-wrap items-center gap-2">
            <MaterialIcon name="newspaper" size="sm" className="text-slate-800 shrink-0" />
            <span>
              {language === 'mr'
                ? 'महाराष्ट्र राज्य दैनिक वृत्तपत्र व ई-पेपर दालन'
                : 'State Daily Newspapers & Broadsheet Reader'}
            </span>
          </h1>
          <p className="text-xs text-slate-500 mt-0.5">
            {language === 'mr'
              ? 'वृत्तपत्र, विभागीय आवृत्ती, दिनांक आणि पृष्ठ क्रमांक निवडून मूळ प्रत व मजकूर वाचा'
              : 'Browse regional newspaper editions, inspect rendered pages, read extracted text, and search content'}
          </p>
        </div>

        <div className="flex flex-wrap lg:flex-nowrap items-end gap-2 shrink-0">
          {/* Publication selector */}
          <div className="flex flex-col gap-0.5">
            {publicationsLoading ? (
              <>
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                  {language === 'mr' ? 'वृत्तपत्र' : 'Publication'}
                </span>
                <Skeleton className="h-9 w-40 rounded-lg" />
              </>
            ) : (
              <>
                <label
                  htmlFor="np-publication-select"
                  className="text-[10px] font-bold uppercase tracking-wider text-slate-500"
                >
                  {language === 'mr' ? 'वृत्तपत्र' : 'Publication'}
                </label>
                <select
                  id="np-publication-select"
                  name="publication_code"
                  value={selectedPublicationCode ?? ''}
                  onChange={(e) => onSelectPublication(e.target.value)}
                  disabled={publications.length === 0}
                  className="h-9 min-w-[160px] max-w-[240px] px-2.5 bg-slate-50 hover:bg-slate-100 border border-slate-300 rounded-lg text-xs font-bold text-slate-800 outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-50"
                >
                  {publications.length === 0 ? (
                    <option value="">
                      {language === 'mr' ? 'वृत्तपत्रे उपलब्ध नाहीत' : 'No publications'}
                    </option>
                  ) : (
                    publications.map((pub) => (
                      <option key={pub.code} value={pub.code}>
                        {getPublicationDisplayName(pub)} ({pub.code})
                      </option>
                    ))
                  )}
                </select>
              </>
            )}
          </div>

          {/* Regional edition selector */}
          <div className="flex flex-col gap-0.5">
            {editionsLoading ? (
              <>
                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                  {language === 'mr' ? 'विभागीय आवृत्ती' : 'Regional Edition'}
                </span>
                <Skeleton className="h-9 w-36 rounded-lg" />
              </>
            ) : (
              <>
                <label
                  htmlFor="np-region-select"
                  className="text-[10px] font-bold uppercase tracking-wider text-slate-500"
                >
                  {language === 'mr' ? 'विभागीय आवृत्ती' : 'Regional Edition'}
                </label>
                <select
                  id="np-region-select"
                  name="edition_code"
                  value={selectedEditionCode ?? ''}
                  onChange={(e) => onSelectEditionCode(e.target.value)}
                  disabled={regionalEditions.length === 0}
                  className="h-9 min-w-[145px] max-w-[220px] px-2.5 bg-slate-50 hover:bg-slate-100 border border-slate-300 rounded-lg text-xs font-bold text-slate-800 outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-50"
                >
                  {regionalEditions.length === 0 ? (
                    <option value="">
                      {language === 'mr' ? 'आवृत्ती उपलब्ध नाही' : 'No editions'}
                    </option>
                  ) : (
                    regionalEditions.map((region) => (
                      <option key={region.editionCode} value={region.editionCode}>
                        {region.label} ({region.editionCode})
                      </option>
                    ))
                  )}
                </select>
              </>
            )}
          </div>

          {/* Calendar date input (strict YYYY-MM-DD, no timezone conversion) */}
          <div className="flex flex-col gap-0.5">
            <label
              htmlFor="np-publish-date"
              className="text-[10px] font-bold uppercase tracking-wider text-slate-500"
            >
              {language === 'mr' ? 'दिनांक (YYYY-MM-DD)' : 'Publish Date'}
            </label>
            <input
              id="np-publish-date"
              name="publish_date"
              type="date"
              value={selectedPublishDate ?? ''}
              onChange={(e) => onSelectPublishDate(e.target.value || null)}
              disabled={!selectedPublicationCode}
              className="h-9 px-2.5 bg-slate-50 hover:bg-slate-100 border border-slate-300 rounded-lg text-xs font-mono font-bold text-slate-800 outline-none focus:ring-2 focus:ring-slate-900 disabled:opacity-50"
              aria-label={language === 'mr' ? 'वृत्तपत्र दिनांक निवडा' : 'Select publication date'}
            />
          </div>

          {/* Explicit refresh button */}
          <button
            type="button"
            onClick={onRefresh}
            disabled={refreshDisabled}
            className="h-9 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-lg text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer disabled:opacity-50 whitespace-nowrap shrink-0"
            title={language === 'mr' ? 'निवड पुन्हा ताजी करा' : 'Refresh edition listing'}
          >
            <MaterialIcon name="refresh" size="xs" />
            <span>{language === 'mr' ? 'ताजे करा' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      {/* Quick available-date pills from returned backend editions */}
      {availableDates.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 pt-2 border-t border-slate-100">
          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500 mr-1">
            {language === 'mr' ? 'उपलब्ध दिनांक:' : 'Available Dates:'}
          </span>
          {availableDates.slice(0, 10).map((isoDate) => {
            const active = isoDate === selectedPublishDate;
            return (
              <button
                key={isoDate}
                type="button"
                onClick={() => onSelectPublishDate(isoDate)}
                aria-pressed={active}
                className={`px-2.5 py-1 rounded-md text-[11px] font-mono font-semibold transition-colors cursor-pointer ${
                  active
                    ? 'bg-slate-900 text-white shadow-xs'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {formatDisplayDate(isoDate, language)}
              </button>
            );
          })}
          {dateLookupLoading && (
            <span className="text-[11px] text-slate-500 ml-2">
              {language === 'mr' ? 'दिनांक तपासत आहे...' : 'Checking date...'}
            </span>
          )}
          {editionsTruncated && (
            <span className="text-[10px] text-amber-700 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded ml-auto">
              {language === 'mr'
                ? 'प्रथम ५०० आवृत्त्या दाखवल्या आहेत; जुन्या तारखेसाठी दिनांक निवडा.'
                : 'Showing recent 500 editions; use Publish Date to look up older historical issues.'}
            </span>
          )}
        </div>
      )}
    </div>
  );
};
