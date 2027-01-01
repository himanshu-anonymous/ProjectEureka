'use client';

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { getEditionDetails, getProcessingStatus, listEditions, listPublications } from './client';
import {
  buildPhase5CHandoff,
  classifyNewspaperError,
  createInitialSelectionState,
  createRequestGuard,
  deriveDatesForRegion,
  deriveRegionalEditions,
  fetchAuthorizedEditionsPagewise,
  newspaperSelectionReducer,
  resolveEditionForSelection,
} from './selection';

/**
 * Predictable, cancellation-safe selection hook for Phase 5B live browsing.
 *
 * When `enabled === false`, executes zero network requests.
 * Does NOT fetch OCR text, page images, or search results (deferred to Phase 5C).
 */
export function useNewspaperSelection(enabled: boolean) {
  const [state, dispatch] = useReducer(newspaperSelectionReducer, undefined, createInitialSelectionState);
  const [pubReloadKey, setPubReloadKey] = useState(0);
  const [editionsReloadKey, setEditionsReloadKey] = useState(0);
  const [detailReloadKey, setDetailReloadKey] = useState(0);

  const guardRef = useRef(createRequestGuard());
  const pubAbortRef = useRef<AbortController | null>(null);
  const editionsAbortRef = useRef<AbortController | null>(null);
  const dateLookupAbortRef = useRef<AbortController | null>(null);
  const detailAbortRef = useRef<AbortController | null>(null);

  // Clean up any in-flight requests on unmount.
  useEffect(() => {
    const guard = guardRef.current;
    return () => {
      guard.invalidate('publications');
      guard.invalidate('editions');
      guard.invalidate('date_lookup');
      guard.invalidate('detail');
      pubAbortRef.current?.abort();
      editionsAbortRef.current?.abort();
      dateLookupAbortRef.current?.abort();
      detailAbortRef.current?.abort();
    };
  }, []);

  // 1. Load publications once when enabled (or explicitly retried).
  useEffect(() => {
    if (!enabled) {
      return;
    }
    pubAbortRef.current?.abort();
    const controller = new AbortController();
    pubAbortRef.current = controller;
    const reqId = guardRef.current.next('publications');

    dispatch({ type: 'PUBLICATIONS_LOAD_START' });
    listPublications({ signal: controller.signal })
      .then((publications) => {
        if (!guardRef.current.isCurrent('publications', reqId) || controller.signal.aborted) {
          return;
        }
        dispatch({ type: 'PUBLICATIONS_LOAD_SUCCESS', publications });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('publications', reqId) || controller.signal.aborted) {
          return;
        }
        const uiError = classifyNewspaperError(err);
        if (uiError.kind === 'aborted') {
          return;
        }
        dispatch({ type: 'PUBLICATIONS_LOAD_ERROR', error: uiError });
      });

    return () => {
      controller.abort();
    };
  }, [enabled, pubReloadKey]);

  // 2. Load authorized editions (bounded pagination) for the selected publication.
  useEffect(() => {
    if (!enabled || !state.selectedPublicationCode) {
      return;
    }
    const pubCode = state.selectedPublicationCode;
    editionsAbortRef.current?.abort();
    const controller = new AbortController();
    editionsAbortRef.current = controller;
    const reqId = guardRef.current.next('editions');

    dispatch({ type: 'EDITIONS_LOAD_START' });
    fetchAuthorizedEditionsPagewise({ publication_code: pubCode }, { signal: controller.signal })
      .then(({ editions, truncated }) => {
        if (!guardRef.current.isCurrent('editions', reqId) || controller.signal.aborted) {
          return;
        }
        dispatch({
          type: 'EDITIONS_LOAD_SUCCESS',
          publicationCode: pubCode,
          editions,
          truncated,
        });
      })
      .catch((err: unknown) => {
        if (!guardRef.current.isCurrent('editions', reqId) || controller.signal.aborted) {
          return;
        }
        const uiError = classifyNewspaperError(err);
        if (uiError.kind === 'aborted') {
          return;
        }
        dispatch({ type: 'EDITIONS_LOAD_ERROR', publicationCode: pubCode, error: uiError });
      });

    return () => {
      controller.abort();
    };
  }, [enabled, state.selectedPublicationCode, editionsReloadKey]);

  // 3. Targeted lookup when user picks an explicit historical date not present in cached editions.
  useEffect(() => {
    if (
      !enabled ||
      !state.selectedPublicationCode ||
      !state.dateExplicitlySelected ||
      !state.selectedPublishDate ||
      !state.editionsLoaded ||
      state.pendingTargetEditionId !== null
    ) {
      return;
    }
    const existing = resolveEditionForSelection(
      state.editions,
      state.selectedEditionCode,
      state.selectedPublishDate
    );
    if (existing) {
      return;
    }

    const pubCode = state.selectedPublicationCode;
    const targetDate = state.selectedPublishDate;
    const scopeCode = state.editionsTruncated ? undefined : (state.selectedEditionCode ?? undefined);
    const lookupKey = `${pubCode}|${scopeCode ?? '*'}|${targetDate}`;
    // Prevent repeated lookups for the exact same (publication, region/scope, date) key
    // once checked — fixes Phase 5B.1 empty-date infinite polling loop.
    if (state.lastDateLookupKey === lookupKey) {
      return;
    }

    dateLookupAbortRef.current?.abort();
    const controller = new AbortController();
    dateLookupAbortRef.current = controller;
    const reqId = guardRef.current.next('date_lookup');

    const debounceTimer = setTimeout(() => {
      dispatch({ type: 'DATE_LOOKUP_START', publicationCode: pubCode, publishDate: targetDate });
      listEditions(
        {
          publication_code: pubCode,
          edition_code: scopeCode,
          publish_date: targetDate,
          limit: 100,
          offset: 0,
        },
        { signal: controller.signal }
      )
        .then((matches) => {
          if (!guardRef.current.isCurrent('date_lookup', reqId) || controller.signal.aborted) {
            return;
          }
          dispatch({
            type: 'DATE_LOOKUP_SUCCESS',
            publicationCode: pubCode,
            publishDate: targetDate,
            matches,
          });
        })
        .catch((err: unknown) => {
          if (!guardRef.current.isCurrent('date_lookup', reqId) || controller.signal.aborted) {
            return;
          }
          const uiError = classifyNewspaperError(err);
          if (uiError.kind === 'aborted') {
            return;
          }
          dispatch({
            type: 'DATE_LOOKUP_ERROR',
            publicationCode: pubCode,
            publishDate: targetDate,
            error: uiError,
          });
        });
    }, 250);

    return () => {
      clearTimeout(debounceTimer);
      controller.abort();
    };
  }, [
    enabled,
    state.selectedPublicationCode,
    state.selectedEditionCode,
    state.selectedPublishDate,
    state.dateExplicitlySelected,
    state.editionsLoaded,
    state.editionsTruncated,
    state.editions,
    state.lastDateLookupKey,
    state.pendingTargetEditionId,
  ]);

  // 4. Load ordered edition details and processing status once per active edition ID.
  useEffect(() => {
    if (!enabled || !state.activeEditionId) {
      return;
    }
    const editionId = state.activeEditionId;
    detailAbortRef.current?.abort();
    const controller = new AbortController();
    detailAbortRef.current = controller;
    const reqId = guardRef.current.next('detail');

    dispatch({ type: 'DETAIL_LOAD_START', editionId });
    Promise.allSettled([
      getEditionDetails(editionId, { signal: controller.signal }),
      getProcessingStatus(editionId, { signal: controller.signal }),
    ])
      .then(([detailRes, statusRes]) => {
        if (!guardRef.current.isCurrent('detail', reqId) || controller.signal.aborted) {
          return;
        }
        if (detailRes.status === 'rejected') {
          const uiError = classifyNewspaperError(detailRes.reason);
          if (uiError.kind === 'aborted') {
            return;
          }
          dispatch({ type: 'DETAIL_LOAD_ERROR', editionId, error: uiError });
          return;
        }
        const processingStatus =
          statusRes.status === 'fulfilled' ? statusRes.value : null;
        dispatch({
          type: 'DETAIL_LOAD_SUCCESS',
          editionId,
          detail: detailRes.value,
          processingStatus,
        });
      });

    return () => {
      controller.abort();
    };
  }, [enabled, state.activeEditionId, detailReloadKey]);

  const regionalEditions = useMemo(
    () => deriveRegionalEditions(state.editions),
    [state.editions]
  );

  const availableDates = useMemo(
    () => deriveDatesForRegion(state.editions, state.selectedEditionCode),
    [state.editions, state.selectedEditionCode]
  );

  const selectedPublication = useMemo(
    () => state.publications.find((p) => p.code === state.selectedPublicationCode) ?? null,
    [state.publications, state.selectedPublicationCode]
  );

  const selectedEditionSummary = useMemo(
    () =>
      resolveEditionForSelection(
        state.editions,
        state.selectedEditionCode,
        state.selectedPublishDate
      ),
    [state.editions, state.selectedEditionCode, state.selectedPublishDate]
  );

  const selectedPage = useMemo(
    () => state.pages.find((p) => p.page_id === state.selectedPageId) ?? null,
    [state.pages, state.selectedPageId]
  );

  const handoff = useMemo(() => buildPhase5CHandoff(state), [state]);

  // Rely on useEffect cleanup functions to abort superseded in-flight requests whenever
  // the relevant selection IDs actually change; manually aborting inside callbacks can
  // strand `detailLoading: true` if a selection callback resolves to the same editionId.
  const selectPublication = useCallback((publicationCode: string) => {
    dispatch({ type: 'SELECT_PUBLICATION', publicationCode });
  }, []);

  const selectEditionCode = useCallback((editionCode: string) => {
    dispatch({ type: 'SELECT_REGION', editionCode });
  }, []);

  const selectPublishDate = useCallback((publishDate: string | null) => {
    dispatch({ type: 'SELECT_DATE', publishDate });
  }, []);

  const selectPage = useCallback((pageId: string) => {
    dispatch({ type: 'SELECT_PAGE', pageId });
  }, []);

  const navigateToSearchResult = useCallback(
    (target: {
      publicationCode: string;
      editionCode: string;
      publishDate: string;
      editionId: string;
      pageId: string;
    }) => {
      dispatch({
        type: 'NAVIGATE_TO_SEARCH_RESULT',
        publicationCode: target.publicationCode,
        editionCode: target.editionCode,
        publishDate: target.publishDate,
        editionId: target.editionId,
        pageId: target.pageId,
      });
    },
    []
  );

  const retryPublications = useCallback(() => {
    setPubReloadKey((k) => k + 1);
  }, []);

  const retryEditions = useCallback(() => {
    setEditionsReloadKey((k) => k + 1);
  }, []);

  const retryEditionDetail = useCallback(() => {
    setDetailReloadKey((k) => k + 1);
  }, []);

  return {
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
  };
}
