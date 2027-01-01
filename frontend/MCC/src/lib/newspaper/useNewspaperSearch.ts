'use client';

import { useCallback, useEffect, useReducer, useRef } from 'react';
import { searchContent } from './client';
import { createRequestGuard } from './selection';
import {
  DEFAULT_SEARCH_LIMIT,
  buildSearchRequestParams,
  classifySearchError,
  createInitialSearchState,
  newspaperSearchReducer,
} from './search';
import type { NewspaperArchiveFilter, NewspaperSearchScope } from './search';

/**
 * Cancellation-safe, explicit-submission Newspaper search hook (Phase 5C).
 *
 * Never fires on keystrokes; only executes on explicit form submit / Search button
 * or bounded Load More pagination. Preserves fuzzy mode and date bounds verbatim.
 */
export function useNewspaperSearch(params: {
  enabled: boolean;
  activeEditionId: string | null;
  activePhysicalPageNumber: number | null;
  publicationCode: string | null;
  editionCode: string | null;
}) {
  const {
    enabled,
    activeEditionId,
    activePhysicalPageNumber,
    publicationCode,
    editionCode,
  } = params;

  const [state, dispatch] = useReducer(newspaperSearchReducer, undefined, createInitialSearchState);
  const guardRef = useRef(createRequestGuard());
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const guard = guardRef.current;
    return () => {
      guard.invalidate('search');
      abortRef.current?.abort();
    };
  }, []);

  const setQueryInput = useCallback((value: string) => {
    dispatch({ type: 'SET_QUERY_INPUT', value });
  }, []);

  const setScope = useCallback((scope: NewspaperSearchScope) => {
    dispatch({ type: 'SET_SCOPE', scope });
  }, []);

  const setArchiveFilter = useCallback((archiveFilter: NewspaperArchiveFilter) => {
    dispatch({ type: 'SET_ARCHIVE_FILTER', archiveFilter });
  }, []);

  const setFuzzy = useCallback((fuzzy: boolean) => {
    dispatch({ type: 'SET_FUZZY', fuzzy });
  }, []);

  const setDateFrom = useCallback((value: string) => {
    dispatch({ type: 'SET_DATE_FROM', value });
  }, []);

  const setDateTo = useCallback((value: string) => {
    dispatch({ type: 'SET_DATE_TO', value });
  }, []);

  const clearSearch = useCallback(() => {
    guardRef.current.invalidate('search');
    abortRef.current?.abort();
    dispatch({ type: 'CLEAR_RESULTS' });
  }, []);

  const submitSearch = useCallback(() => {
    if (!enabled) {
      return;
    }
    const built = buildSearchRequestParams({
      query: state.queryInput,
      scope: state.scope,
      archiveFilter: state.archiveFilter,
      fuzzy: state.fuzzy,
      activeEditionId,
      activePhysicalPageNumber,
      publicationCode,
      editionCode,
      dateFrom: state.dateFrom,
      dateTo: state.dateTo,
      limit: DEFAULT_SEARCH_LIMIT,
      offset: 0,
    });
    if (!built.ok) {
      dispatch({ type: 'SEARCH_ERROR', error: built.error });
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = guardRef.current.next('search');

    dispatch({
      type: 'SEARCH_START',
      query: built.params.q,
      scope: state.scope,
      archiveFilter: state.archiveFilter,
      fuzzy: built.params.fuzzy === true,
      editionId: built.params.edition_id ?? null,
      physicalPageNumber: built.params.physical_page_number ?? null,
      dateFrom: built.params.date_from ?? null,
      dateTo: built.params.date_to ?? null,
    });

    searchContent(built.params, { signal: controller.signal })
      .then((response) => {
        if (!guardRef.current.isCurrent('search', reqId) || controller.signal.aborted) {
          return;
        }
        dispatch({ type: 'SEARCH_SUCCESS', response, append: false });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('search', reqId) || controller.signal.aborted) {
          return;
        }
        const searchErr = classifySearchError(err);
        if (searchErr.kind === 'aborted') {
          return;
        }
        dispatch({ type: 'SEARCH_ERROR', error: searchErr });
      });
  }, [
    enabled,
    state.queryInput,
    state.scope,
    state.archiveFilter,
    state.fuzzy,
    state.dateFrom,
    state.dateTo,
    activeEditionId,
    activePhysicalPageNumber,
    publicationCode,
    editionCode,
  ]);

  const loadMore = useCallback(() => {
    if (!enabled || !state.hasMore || state.loading || state.loadingMore || !state.submittedQuery) {
      return;
    }
    const scope = state.submittedScope ?? 'archive';
    const built = buildSearchRequestParams({
      query: state.submittedQuery,
      scope,
      archiveFilter: state.submittedArchiveFilter,
      fuzzy: state.submittedFuzzy,
      activeEditionId: state.submittedEditionId,
      activePhysicalPageNumber: state.submittedPhysicalPageNumber,
      publicationCode,
      editionCode,
      dateFrom: state.submittedDateFrom,
      dateTo: state.submittedDateTo,
      limit: state.limit,
      offset: state.offset,
    });
    if (!built.ok) {
      dispatch({ type: 'SEARCH_ERROR', error: built.error });
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = guardRef.current.next('search');

    dispatch({ type: 'SEARCH_MORE_START' });
    searchContent(built.params, { signal: controller.signal })
      .then((response) => {
        if (!guardRef.current.isCurrent('search', reqId) || controller.signal.aborted) {
          return;
        }
        dispatch({ type: 'SEARCH_SUCCESS', response, append: true });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('search', reqId) || controller.signal.aborted) {
          return;
        }
        const searchErr = classifySearchError(err);
        if (searchErr.kind === 'aborted') {
          return;
        }
        dispatch({ type: 'SEARCH_ERROR', error: searchErr });
      });
  }, [enabled, state, publicationCode, editionCode]);

  return {
    state,
    setQueryInput,
    setScope,
    setArchiveFilter,
    setFuzzy,
    setDateFrom,
    setDateTo,
    submitSearch,
    loadMore,
    clearSearch,
  };
}
