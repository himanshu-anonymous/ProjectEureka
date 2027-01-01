'use client';

import React from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import { formatDisplayDate } from '@/lib/newspaper/selection';
import type { NewspaperSearchState } from '@/lib/newspaper/search';
import type { NewspaperSearchHitDTO } from '@/lib/newspaper/types';

interface NewspaperSearchResultsProps {
  language: 'en' | 'mr';
  searchState: NewspaperSearchState;
  activePageId: string | null;
  onSelectHit: (hit: NewspaperSearchHitDTO) => void;
  onLoadMore: () => void;
  onRetrySearch: () => void;
  onCloseResults: () => void;
}

export const NewspaperSearchResults: React.FC<NewspaperSearchResultsProps> = ({
  language,
  searchState,
  activePageId,
  onSelectHit,
  onLoadMore,
  onRetrySearch,
  onCloseResults,
}) => {
  if (!searchState.hasSearched && !searchState.error) {
    return null;
  }

  return (
    <section
      aria-label={language === 'mr' ? 'शोध निकाल' : 'Search results'}
      className="bg-white rounded-xl border border-slate-200 shadow-2xs overflow-hidden"
    >
      <div className="px-3.5 py-2 border-b border-slate-200 bg-slate-50 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0 text-xs">
          <span className="font-bold text-slate-900">
            {language === 'mr' ? 'शोध निकाल' : 'Search Results'}
            {!searchState.loading && !searchState.error && searchState.hasSearched && (
              <span className="font-mono font-semibold text-slate-600 ml-1">
                ({searchState.hits.length}
                {searchState.hasMore ? '+' : ''})
              </span>
            )}
          </span>
          {searchState.submittedQuery && (
            <span className="text-slate-600 truncate max-w-[240px]">
              “{searchState.submittedQuery}”
            </span>
          )}
          {searchState.fuzzyApplied && (
            <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-amber-100 text-amber-900 border border-amber-200 whitespace-nowrap">
              {language === 'mr' ? 'समान शब्दलेखन समाविष्ट' : 'Includes similar spellings'}
            </span>
          )}
          {searchState.effectiveDateFrom && searchState.effectiveDateTo && (
            <span className="text-[10px] font-mono text-slate-500 whitespace-nowrap">
              {searchState.effectiveDateFrom} → {searchState.effectiveDateTo}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={onCloseResults}
          aria-label={language === 'mr' ? 'निकाल बंद करा' : 'Close search results'}
          className="h-6 px-2 rounded text-[11px] font-semibold text-slate-600 hover:bg-slate-200/70 flex items-center gap-1 cursor-pointer focus:outline-none focus:ring-2 focus:ring-slate-900"
        >
          <MaterialIcon name="close" size="xs" />
          <span>{language === 'mr' ? 'बंद करा' : 'Hide'}</span>
        </button>
      </div>

      {/* Error banner */}
      {searchState.error && (
        <div
          role="alert"
          className={`px-3.5 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs ${
            searchState.error.kind === 'unauthenticated' ||
            searchState.error.kind === 'forbidden' ||
            searchState.error.kind === 'timeout'
              ? 'bg-amber-50 text-amber-900'
              : 'bg-red-50 text-red-900'
          }`}
        >
          <div className="flex items-start gap-2">
            <MaterialIcon name="warning" size="xs" className="mt-0.5 shrink-0" />
            <span>{searchState.error.message}</span>
          </div>
          {searchState.error.canRetry && (
            <button
              type="button"
              onClick={onRetrySearch}
              className="h-7 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-900 rounded-md text-xs font-semibold shrink-0 cursor-pointer"
            >
              {language === 'mr' ? 'पुन्हा शोधा' : 'Retry Search'}
            </button>
          )}
        </div>
      )}

      {/* Initial search loading skeleton */}
      {searchState.loading && (
        <div className="p-3.5 space-y-2.5" aria-busy="true">
          <Skeleton className="h-12 w-full rounded-lg" />
          <Skeleton className="h-12 w-full rounded-lg" />
        </div>
      )}

      {/* Zero matches */}
      {!searchState.loading && !searchState.error && searchState.hasSearched && searchState.hits.length === 0 && (
        <div className="px-4 py-5 text-center space-y-1">
          <p className="text-xs font-semibold text-slate-800">
            {language === 'mr' ? 'कोणताही जुळणारा मजकूर आढळला नाही.' : 'No matching pages found.'}
          </p>
          <p className="text-[11px] text-slate-500">
            {language === 'mr'
              ? 'वेगळा शब्द वापरून पहा, व्याप्ती बदला किंवा समान शब्दलेखन पर्याय निवडा.'
              : 'Try another keyword, broaden the search scope, or enable "Include similar spellings".'}
          </p>
        </div>
      )}

      {/* Result list */}
      {!searchState.loading && searchState.hits.length > 0 && (
        <ul className="divide-y divide-slate-100 max-h-[260px] overflow-y-auto">
          {searchState.hits.map((hit) => {
            const isCurrent = hit.page_id === activePageId;
            const isFuzzy = hit.match_mode === 'trigram_fuzzy';
            return (
              <li key={hit.page_id}>
                <button
                  type="button"
                  onClick={() => onSelectHit(hit)}
                  aria-current={isCurrent ? 'true' : undefined}
                  className={`w-full text-left px-3.5 py-2.5 transition-colors cursor-pointer focus:outline-none focus:ring-2 focus:ring-inset focus:ring-slate-900 ${
                    isCurrent ? 'bg-blue-50/80' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold text-slate-900">
                      <span>{hit.publication_name}</span>
                      <span className="text-slate-400">•</span>
                      <span className="font-mono text-slate-700">{hit.edition_code}</span>
                      <span className="text-slate-400">•</span>
                      <span className="font-mono text-slate-600">
                        {formatDisplayDate(hit.publish_date, language)}
                      </span>
                      <span className="text-slate-400">•</span>
                      <span className="font-mono text-slate-900">
                        {language === 'mr'
                          ? `पृष्ठ ${hit.physical_page_number}`
                          : `Page ${hit.physical_page_number}`}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5 shrink-0">
                      <span
                        className={`text-[10px] font-semibold px-1.5 py-0.5 rounded border whitespace-nowrap ${
                          isFuzzy
                            ? 'bg-amber-50 text-amber-800 border-amber-200'
                            : 'bg-emerald-50 text-emerald-800 border-emerald-200'
                        }`}
                      >
                        {isFuzzy
                          ? language === 'mr'
                            ? 'समान जुळणी'
                            : 'Similar spelling'
                          : language === 'mr'
                            ? 'अचूक जुळणी'
                            : 'Exact match'}
                      </span>
                    </div>
                  </div>

                  {hit.snippet && (
                    <p
                      lang="mr"
                      className="text-xs text-slate-600 mt-1 line-clamp-2 break-words"
                    >
                      {hit.snippet}
                    </p>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {/* Load more pagination */}
      {!searchState.loading && searchState.hasMore && (
        <div className="px-3.5 py-2 border-t border-slate-100 bg-slate-50 flex justify-center">
          <button
            type="button"
            onClick={onLoadMore}
            disabled={searchState.loadingMore}
            className="h-7 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-800 rounded-md text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            {searchState.loadingMore
              ? language === 'mr'
                ? 'अधिक लोड होत आहे...'
                : 'Loading more...'
              : language === 'mr'
                ? 'अधिक निकाल दाखवा'
                : 'Load More Results'}
          </button>
        </div>
      )}
    </section>
  );
};
