'use client';

import React from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { MAX_ARCHIVE_WINDOW_DAYS } from '@/lib/newspaper/search';
import type {
  NewspaperArchiveFilter,
  NewspaperSearchScope,
  NewspaperSearchState,
} from '@/lib/newspaper/search';

interface NewspaperSearchProps {
  language: 'en' | 'mr';
  searchState: NewspaperSearchState;
  hasActiveEdition: boolean;
  activePhysicalPageNumber: number | null;
  onQueryChange: (value: string) => void;
  onScopeChange: (scope: NewspaperSearchScope) => void;
  onArchiveFilterChange: (filter: NewspaperArchiveFilter) => void;
  onFuzzyChange: (fuzzy: boolean) => void;
  onDateFromChange: (value: string) => void;
  onDateToChange: (value: string) => void;
  onSubmit: () => void;
  onClear: () => void;
}

export const NewspaperSearch: React.FC<NewspaperSearchProps> = ({
  language,
  searchState,
  hasActiveEdition,
  activePhysicalPageNumber,
  onQueryChange,
  onScopeChange,
  onArchiveFilterChange,
  onFuzzyChange,
  onDateFromChange,
  onDateToChange,
  onSubmit,
  onClear,
}) => {
  const handleFormSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSubmit();
  };

  return (
    <form
      onSubmit={handleFormSubmit}
      role="search"
      aria-label={language === 'mr' ? 'वृत्तपत्र मजकूर शोध' : 'Search newspaper text'}
      className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-2xs space-y-2.5"
    >
      <div className="flex flex-col lg:flex-row lg:items-end gap-2.5">
        <div className="flex-1 min-w-0">
          <label
            htmlFor="np-search-input"
            className="block text-[10px] font-bold uppercase tracking-wider text-slate-500 mb-0.5"
          >
            {language === 'mr' ? 'मराठी किंवा इंग्रजी शोध' : 'Search Marathi or English Text'}
          </label>
          <div className="relative">
            <MaterialIcon
              name="search"
              size="xs"
              className="text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
            />
            <input
              id="np-search-input"
              name="newspaper_query"
              type="search"
              value={searchState.queryInput}
              onChange={(e) => onQueryChange(e.target.value)}
              placeholder={
                language === 'mr'
                  ? 'उदा. कोकण महामार्ग, पाणी, 2026...'
                  : 'e.g. मराठी शब्द, Mumbai, मंत्रिमंडळ, २०२६...'
              }
              className="h-9 w-full pl-8 pr-3 bg-slate-50 focus:bg-white border border-slate-300 rounded-lg text-xs text-slate-900 placeholder:text-slate-400 outline-none focus:ring-2 focus:ring-slate-900"
            />
          </div>
        </div>

        <div className="flex flex-wrap sm:flex-nowrap items-end gap-2 shrink-0">
          <div className="flex flex-col gap-0.5">
            <label
              htmlFor="np-search-scope"
              className="text-[10px] font-bold uppercase tracking-wider text-slate-500"
            >
              {language === 'mr' ? 'शोध व्याप्ती' : 'Scope'}
            </label>
            <select
              id="np-search-scope"
              name="search_scope"
              value={searchState.scope}
              onChange={(e) => onScopeChange(e.target.value as NewspaperSearchScope)}
              className="h-9 px-2.5 bg-slate-50 hover:bg-slate-100 border border-slate-300 rounded-lg text-xs font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-slate-900"
            >
              <option value="current_edition" disabled={!hasActiveEdition}>
                {language === 'mr' ? 'सध्याची आवृत्ती' : 'Current Edition'}
              </option>
              <option
                value="current_page"
                disabled={!hasActiveEdition || activePhysicalPageNumber === null}
              >
                {activePhysicalPageNumber !== null
                  ? language === 'mr'
                    ? `सध्याचे पृष्ठ (${activePhysicalPageNumber})`
                    : `Current Page (${activePhysicalPageNumber})`
                  : language === 'mr'
                    ? 'सध्याचे पृष्ठ'
                    : 'Current Page'}
              </option>
              <option value="archive">
                {language === 'mr' ? 'संग्रह (Archive)' : 'Archive'}
              </option>
            </select>
          </div>

          <button
            type="submit"
            disabled={searchState.loading}
            className="h-9 px-4 bg-slate-900 hover:bg-slate-800 text-white rounded-lg text-xs font-semibold transition-colors flex items-center gap-1.5 cursor-pointer disabled:opacity-50 whitespace-nowrap shrink-0 focus:outline-none focus:ring-2 focus:ring-offset-1 focus:ring-slate-900"
          >
            <MaterialIcon name="search" size="xs" />
            <span>
              {searchState.loading
                ? language === 'mr'
                  ? 'शोध सुरू...'
                  : 'Searching...'
                : language === 'mr'
                  ? 'शोधा'
                  : 'Search'}
            </span>
          </button>

          {(searchState.hasSearched || searchState.queryInput) && (
            <button
              type="button"
              onClick={onClear}
              className="h-9 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-700 rounded-lg text-xs font-semibold transition-colors cursor-pointer whitespace-nowrap shrink-0 focus:outline-none focus:ring-2 focus:ring-slate-900"
            >
              {language === 'mr' ? 'साफ करा' : 'Clear'}
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <label
          htmlFor="np-search-fuzzy"
          className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer select-none"
        >
          <input
            id="np-search-fuzzy"
            name="fuzzy"
            type="checkbox"
            checked={searchState.fuzzy}
            onChange={(e) => onFuzzyChange(e.target.checked)}
            className="w-3.5 h-3.5 rounded border-slate-300 text-slate-900 focus:ring-slate-900"
          />
          <span>
            {language === 'mr' ? 'समान शब्दलेखन समाविष्ट करा' : 'Include similar spellings'}
          </span>
        </label>

        {searchState.scope === 'archive' && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <label htmlFor="np-search-archive-filter" className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
              {language === 'mr' ? 'अधिकृत स्तर' : 'Filter'}
            </label>
            <select
              id="np-search-archive-filter"
              name="archive_filter"
              value={searchState.archiveFilter}
              onChange={(e) => onArchiveFilterChange(e.target.value as NewspaperArchiveFilter)}
              className="h-7 px-2 bg-slate-50 border border-slate-300 rounded text-[11px] font-semibold text-slate-800 outline-none focus:ring-2 focus:ring-slate-900"
            >
              <option value="all">
                {language === 'mr' ? 'सर्व वृत्तपत्रे' : 'All Publications'}
              </option>
              <option value="publication">
                {language === 'mr' ? 'सध्याचे वृत्तपत्र' : 'Current Publication'}
              </option>
              <option value="edition">
                {language === 'mr' ? 'सध्याचे वृत्तपत्र व विभाग' : 'Current Pub & Region'}
              </option>
            </select>
            <label htmlFor="np-search-date-from" className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
              {language === 'mr' ? 'पासून' : 'From'}
            </label>
            <input
              id="np-search-date-from"
              name="date_from"
              type="date"
              value={searchState.dateFrom}
              onChange={(e) => onDateFromChange(e.target.value)}
              className="h-7 px-2 bg-slate-50 border border-slate-300 rounded text-[11px] font-mono text-slate-800 outline-none focus:ring-2 focus:ring-slate-900"
            />
            <label htmlFor="np-search-date-to" className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
              {language === 'mr' ? 'पर्यंत' : 'To'}
            </label>
            <input
              id="np-search-date-to"
              name="date_to"
              type="date"
              value={searchState.dateTo}
              onChange={(e) => onDateToChange(e.target.value)}
              className="h-7 px-2 bg-slate-50 border border-slate-300 rounded text-[11px] font-mono text-slate-800 outline-none focus:ring-2 focus:ring-slate-900"
            />
            <span className="text-[10px] text-slate-500">
              {language === 'mr'
                ? `(कमाल ${MAX_ARCHIVE_WINDOW_DAYS} दिवस)`
                : `(Default 7d, max ${MAX_ARCHIVE_WINDOW_DAYS}d)`}
            </span>
          </div>
        )}
      </div>
    </form>
  );
};
