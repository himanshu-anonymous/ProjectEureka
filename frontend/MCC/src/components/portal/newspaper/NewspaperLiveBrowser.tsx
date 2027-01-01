'use client';

import React, { useEffect, useMemo } from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { Skeleton } from '@/components/shared/Skeleton';
import { useDashboardStore } from '@/stores/dashboardStore';
import { formatDisplayDate } from '@/lib/newspaper/selection';
import type { NewspaperUiError } from '@/lib/newspaper/selection';
import { useNewspaperSelection } from '@/lib/newspaper/useNewspaperSelection';
import { useNewspaperPageContent } from '@/lib/newspaper/useNewspaperPageContent';
import { useNewspaperSearch } from '@/lib/newspaper/useNewspaperSearch';
import type { NewspaperSearchHitDTO } from '@/lib/newspaper/types';
import { NewspaperPageNavigation } from './NewspaperPageNavigation';
import { NewspaperSelectionBar } from './NewspaperSelectionBar';
import { NewspaperSearch } from './NewspaperSearch';
import { NewspaperSearchResults } from './NewspaperSearchResults';
import { NewspaperPageViewer } from './NewspaperPageViewer';
import { NewspaperTextPanel } from './NewspaperTextPanel';
import { NewspaperOperations } from './NewspaperOperations';

interface ErrorPanelProps {
  error: NewspaperUiError;
  language: 'en' | 'mr';
  onRetry?: () => void;
}

const ErrorPanel: React.FC<ErrorPanelProps> = ({ error, language, onRetry }) => {
  const isAuth = error.kind === 'unauthenticated' || error.kind === 'forbidden';
  const colorClass = isAuth
    ? 'bg-amber-50 border-amber-300 text-amber-900'
    : 'bg-red-50 border-red-200 text-red-900';

  return (
    <div
      role="alert"
      className={`rounded-xl border p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 ${colorClass}`}
    >
      <div className="space-y-0.5">
        <div className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5">
          <MaterialIcon name="warning" size="xs" />
          <span>{error.errorCode}</span>
          {error.status > 0 && <span className="font-mono opacity-80">HTTP {error.status}</span>}
        </div>
        <p className="text-xs">{error.message}</p>
      </div>
      {error.canRetry && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="h-8 px-3 bg-white hover:bg-slate-100 border border-slate-300 text-slate-900 rounded-lg text-xs font-semibold shrink-0 cursor-pointer"
        >
          {language === 'mr' ? 'पुन्हा प्रयत्न करा' : 'Retry'}
        </button>
      )}
    </div>
  );
};

export const NewspaperLiveBrowser: React.FC = () => {
  const { language } = useDashboardStore();
  const {
    state,
    regionalEditions,
    availableDates,
    selectedPublication,
    selectedEditionSummary,
    selectedPage,
    handoff,
    selectPublication,
    selectEditionCode,
    selectPublishDate,
    selectPage,
    navigateToSearchResult,
    retryPublications,
    retryEditions,
    retryEditionDetail,
  } = useNewspaperSelection(true);

  const isAuthBlocked =
    state.publicationsError?.kind === 'unauthenticated' ||
    state.publicationsError?.kind === 'forbidden' ||
    state.detailError?.kind === 'unauthenticated' ||
    state.detailError?.kind === 'forbidden';

  const contentEnabled =
    !isAuthBlocked &&
    !state.detailLoading &&
    !state.detailError &&
    Boolean(handoff?.editionId && handoff?.selectedPageId);

  const { imageState, textState, switchVariant, retryImage, retryText } = useNewspaperPageContent({
    enabled: contentEnabled,
    editionId: contentEnabled ? (handoff?.editionId ?? null) : null,
    pageId: contentEnabled ? (handoff?.selectedPageId ?? null) : null,
    pageMeta: contentEnabled ? selectedPage : null,
  });

  const textStatus = textState.data?.status;
  useEffect(() => {
    if (!contentEnabled || textState.loading || textState.error || !textStatus) return;
    if (['PENDING', 'QUEUED', 'PROCESSING', 'RETRY_ELIGIBLE', 'REMOTE_PENDING'].includes(textStatus)) {
      const timer = window.setTimeout(retryText, 15000);
      return () => window.clearTimeout(timer);
    }
    if (selectedPage?.status === 'REMOTE_PENDING' && ['COMPLETED', 'FAILED'].includes(textStatus)) {
      retryEditionDetail();
    }
  }, [contentEnabled, selectedPage?.status, textState.loading, textState.error, textStatus,
    retryText, retryEditionDetail]);

  const search = useNewspaperSearch({
    enabled: !isAuthBlocked,
    activeEditionId: state.activeEditionId,
    activePhysicalPageNumber: selectedPage?.physical_page_number ?? null,
    publicationCode: state.selectedPublicationCode,
    editionCode: state.selectedEditionCode,
  });

  const handleRefresh = () => {
    if (!state.publicationsLoaded || state.publicationsError) {
      retryPublications();
      return;
    }
    retryEditions();
    if (state.activeEditionId) {
      retryEditionDetail();
    }
    if (contentEnabled) {
      retryImage();
      retryText();
    }
  };

  const handleSelectSearchHit = (hit: NewspaperSearchHitDTO) => {
    navigateToSearchResult({
      publicationCode: hit.publication_code,
      editionCode: hit.edition_code,
      publishDate: hit.publish_date,
      editionId: hit.edition_id,
      pageId: hit.page_id,
    });
  };

  const hasEditionMatch = Boolean(
    (selectedEditionSummary && state.activeEditionId) ||
      (state.pendingTargetEditionId && state.activeEditionId === state.pendingTargetEditionId)
  );

  // Only highlight exact matches when search actually ran in exact mode (not trigram fuzzy).
  const activeHighlightQuery = useMemo(() => {
    if (!search.state.submittedQuery || search.state.fuzzyApplied) {
      return null;
    }
    return search.state.submittedQuery;
  }, [search.state.submittedQuery, search.state.fuzzyApplied]);

  return (
    <div className="p-3 sm:p-5 max-w-[1780px] w-full min-w-0 mx-auto space-y-3.5 overflow-x-hidden">
      {state.publicationsLoaded && !isAuthBlocked && (
        <NewspaperOperations edition={selectedEditionSummary} page={selectedPage}
          reload={handleRefresh} reloadPublications={retryPublications} mr={language === 'mr'} />
      )}
      <NewspaperSelectionBar
        language={language}
        publications={state.publications}
        publicationsLoading={state.publicationsLoading}
        selectedPublicationCode={state.selectedPublicationCode}
        onSelectPublication={selectPublication}
        regionalEditions={regionalEditions}
        editionsLoading={state.editionsLoading}
        editionsTruncated={state.editionsTruncated}
        selectedEditionCode={state.selectedEditionCode}
        onSelectEditionCode={selectEditionCode}
        availableDates={availableDates}
        selectedPublishDate={state.selectedPublishDate}
        dateLookupLoading={state.dateLookupLoading}
        onSelectPublishDate={selectPublishDate}
        onRefresh={handleRefresh}
        refreshDisabled={state.publicationsLoading || state.editionsLoading || state.detailLoading}
      />

      {/* Search bar (explicit submission only; zero keystroke auto-querying) */}
      {!state.publicationsError && (
        <NewspaperSearch
          language={language}
          searchState={search.state}
          hasActiveEdition={Boolean(state.activeEditionId)}
          activePhysicalPageNumber={selectedPage?.physical_page_number ?? null}
          onQueryChange={search.setQueryInput}
          onScopeChange={search.setScope}
          onArchiveFilterChange={search.setArchiveFilter}
          onFuzzyChange={search.setFuzzy}
          onDateFromChange={search.setDateFrom}
          onDateToChange={search.setDateTo}
          onSubmit={search.submitSearch}
          onClear={search.clearSearch}
        />
      )}

      {/* Search results remain visible across clicks so officers can review multiple hits */}
      {!isAuthBlocked && (
        <NewspaperSearchResults
          language={language}
          searchState={search.state}
          activePageId={state.selectedPageId}
          onSelectHit={handleSelectSearchHit}
          onLoadMore={search.loadMore}
          onRetrySearch={search.submitSearch}
          onCloseResults={search.clearSearch}
        />
      )}

      {/* Publication error */}
      {state.publicationsError && (
        <ErrorPanel error={state.publicationsError} language={language} onRetry={retryPublications} />
      )}

      {/* No publications */}
      {!state.publicationsLoading &&
        !state.publicationsError &&
        state.publicationsLoaded &&
        state.publications.length === 0 && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="newspaper" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'कोणतेही वृत्तपत्र उपलब्ध नाही' : 'No Publications Available'}
            </h2>
            <p className="text-xs text-slate-500">
              {language === 'mr'
                ? 'सध्या अधिकृत खात्यासाठी कोणतेही सक्रिय वृत्तपत्र नोंदवलेले नाही.'
                : 'No active newspaper publications were returned.'}
            </p>
          </div>
        )}

      {/* Editions error */}
      {state.editionsError && (
        <ErrorPanel error={state.editionsError} language={language} onRetry={retryEditions} />
      )}

      {/* Date lookup error */}
      {state.dateLookupError && (
        <ErrorPanel error={state.dateLookupError} language={language} onRetry={retryEditions} />
      )}

      {/* No matching edition for selected publication / region / date */}
      {selectedPublication &&
        !state.publicationsError &&
        !state.editionsLoading &&
        !state.editionsError &&
        !state.dateLookupLoading &&
        state.editionsLoaded &&
        !hasEditionMatch && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="calendar_today" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'निवडलेल्या दिनांकासाठी आवृत्ती उपलब्ध नाही' : 'No Matching Edition Found'}
            </h2>
            <p className="text-xs text-slate-500">
              {state.selectedPublishDate
                ? language === 'mr'
                  ? `${selectedPublication.display_name} (${state.selectedEditionCode ?? 'सर्व'}) — ${formatDisplayDate(state.selectedPublishDate, language)} (${state.selectedPublishDate})`
                  : `No authorized issue found for ${selectedPublication.display_name}${state.selectedEditionCode ? ` / ${state.selectedEditionCode}` : ''} on ${formatDisplayDate(state.selectedPublishDate, language)} (${state.selectedPublishDate}).${state.editionsTruncated ? ' Initial discovery loaded only the most recent 500 editions; try selecting another region or date.' : ''}`
                : language === 'mr'
                  ? `${selectedPublication.display_name} साठी सध्या कोणतीही अधिकृत आवृत्ती उपलब्ध नाही.`
                  : `No authorized editions are currently available for ${selectedPublication.display_name}.${state.editionsTruncated ? ' Discovery was truncated at 500 recent editions.' : ''}`}
            </p>
          </div>
        )}

      {/* Detail error */}
      {state.detailError && (
        <ErrorPanel error={state.detailError} language={language} onRetry={retryEditionDetail} />
      )}

      {/* Page inventory loading skeleton */}
      {state.detailLoading && (
        <div className="space-y-3" aria-busy="true">
          <div className="bg-white rounded-xl border border-slate-200 p-3 flex items-center gap-2 overflow-hidden">
            {Array.from({ length: 8 }).map((_, i) => (
              <Skeleton key={i} className="h-8 w-10 rounded-lg shrink-0" />
            ))}
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.45fr)_minmax(340px,1fr)] gap-3.5">
            <Skeleton className="h-[520px] rounded-xl" />
            <Skeleton className="h-[520px] rounded-xl" />
          </div>
        </div>
      )}

      {/* Dynamic physical page navigation */}
      {!state.detailLoading && !state.detailError && state.editionDetail && state.pages.length > 0 && (
        <NewspaperPageNavigation
          language={language}
          pages={state.pages}
          selectedPageId={state.selectedPageId}
          expectedPageCount={state.editionDetail.edition.expected_page_count}
          editionStatus={state.processingStatus?.edition_status ?? state.editionDetail.edition.status}
          onSelectPage={selectPage}
        />
      )}

      {/* Empty page inventory for a valid edition */}
      {!state.detailLoading &&
        !state.detailError &&
        state.editionDetail &&
        state.pages.length === 0 && (
          <div className="bg-white rounded-xl border border-slate-200 p-8 text-center space-y-1.5">
            <MaterialIcon name="description" size="md" className="text-slate-400 mx-auto" />
            <h2 className="text-sm font-bold text-slate-900">
              {language === 'mr' ? 'या आवृत्तीसाठी पृष्ठे अद्याप उपलब्ध नाहीत' : 'No Pages Available Yet'}
            </h2>
            <p className="text-xs text-slate-500">
              {language === 'mr'
                ? `आवृत्ती स्थिती: ${state.editionDetail.edition.status}`
                : `Edition status: ${state.editionDetail.edition.status}. Pages will appear once registered.`}
            </p>
          </div>
        )}

      {/* Reading workspace: Static image viewer + independent extracted text panel */}
      {!state.detailLoading && !state.detailError && handoff && (
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.45fr)_minmax(340px,1fr)] gap-3.5 items-start min-w-0">
          <NewspaperPageViewer
            language={language}
            handoff={handoff}
            imageState={imageState}
            onRetryImage={retryImage}
            onSwitchVariant={switchVariant}
          />
          <NewspaperTextPanel
            language={language}
            handoff={handoff}
            pageMeta={selectedPage}
            textState={textState}
            highlightQuery={activeHighlightQuery}
            onRetryText={retryText}
          />
        </div>
      )}
    </div>
  );
};
