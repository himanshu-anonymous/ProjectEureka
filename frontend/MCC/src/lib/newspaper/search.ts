/**
 * Pure Newspaper search state, request builder, date-range guardrail validation,
 * pagination deduplication, and error classification (Phase 5C).
 *
 * Uses erasable-only TypeScript syntax with zero React/DOM dependencies.
 */

import { isValidIsoDate } from './config';
import { classifyNewspaperError } from './selection';
import type { NewspaperUiError } from './selection';
import { NewspaperClientError } from './types';
import type {
  NewspaperSearchHitDTO,
  NewspaperSearchParams,
  NewspaperSearchResponseDTO,
} from './types';

export type NewspaperSearchScope = 'current_edition' | 'current_page' | 'archive';
export type NewspaperArchiveFilter = 'all' | 'publication' | 'edition';

export const DEFAULT_SEARCH_LIMIT = 20;
export const MAX_ARCHIVE_WINDOW_DAYS = 30;

export type NewspaperSearchErrorKind =
  | 'empty_query'
  | 'invalid_date_range'
  | 'timeout'
  | 'unauthenticated'
  | 'forbidden'
  | 'unavailable'
  | 'aborted'
  | 'unexpected';

export interface NewspaperSearchError {
  kind: NewspaperSearchErrorKind;
  status: number;
  errorCode: string;
  message: string;
  canRetry: boolean;
}

export interface NewspaperSearchState {
  queryInput: string;
  scope: NewspaperSearchScope;
  archiveFilter: NewspaperArchiveFilter;
  fuzzy: boolean;
  dateFrom: string; // strict YYYY-MM-DD or ''
  dateTo: string; // strict YYYY-MM-DD or ''

  submittedQuery: string | null;
  submittedScope: NewspaperSearchScope | null;
  submittedArchiveFilter: NewspaperArchiveFilter;
  submittedFuzzy: boolean;
  submittedEditionId: string | null;
  submittedPhysicalPageNumber: number | null;
  submittedDateFrom: string | null;
  submittedDateTo: string | null;

  hasSearched: boolean;
  loading: boolean;
  loadingMore: boolean;
  error: NewspaperSearchError | null;

  hits: NewspaperSearchHitDTO[];
  limit: number;
  offset: number;
  hasMore: boolean;
  fuzzyApplied: boolean;
  effectiveDateFrom: string | null;
  effectiveDateTo: string | null;
  queryNormalized: string | null;
}

export function createInitialSearchState(): NewspaperSearchState {
  return {
    queryInput: '',
    scope: 'current_edition',
    archiveFilter: 'all',
    fuzzy: false,
    dateFrom: '',
    dateTo: '',
    submittedQuery: null,
    submittedScope: null,
    submittedArchiveFilter: 'all',
    submittedFuzzy: false,
    submittedEditionId: null,
    submittedPhysicalPageNumber: null,
    submittedDateFrom: null,
    submittedDateTo: null,
    hasSearched: false,
    loading: false,
    loadingMore: false,
    error: null,
    hits: [],
    limit: DEFAULT_SEARCH_LIMIT,
    offset: 0,
    hasMore: false,
    fuzzyApplied: false,
    effectiveDateFrom: null,
    effectiveDateTo: null,
    queryNormalized: null,
  };
}

/** Count inclusive calendar days between two strict `YYYY-MM-DD` strings in UTC. */
export function countInclusiveCalendarDays(dateFrom: string, dateTo: string): number | null {
  if (!isValidIsoDate(dateFrom) || !isValidIsoDate(dateTo)) {
    return null;
  }
  const [y1, m1, d1] = dateFrom.split('-').map(Number);
  const [y2, m2, d2] = dateTo.split('-').map(Number);
  const startMs = Date.UTC(y1, m1 - 1, d1);
  const endMs = Date.UTC(y2, m2 - 1, d2);
  if (endMs < startMs) {
    return -1;
  }
  return Math.floor((endMs - startMs) / 86_400_000) + 1;
}

export interface SearchParamBuildResult {
  ok: true;
  params: NewspaperSearchParams;
}

export interface SearchParamBuildFailure {
  ok: false;
  error: NewspaperSearchError;
}

/**
 * Construct validated `NewspaperSearchParams` matching backend contracts.
 *
 * Key invariants:
 * - Current edition & current page always include `edition_id` so historical editions
 *   bypass the 7-day default archive window.
 * - Archive mode enforces valid `YYYY-MM-DD` order and <=30 day inclusive span without
 *   timezone shifting.
 * - `fuzzy` is ALWAYS passed explicitly (`true` or `false`).
 */
export function buildSearchRequestParams(input: {
  query: string;
  scope: NewspaperSearchScope;
  archiveFilter?: NewspaperArchiveFilter;
  fuzzy: boolean;
  activeEditionId: string | null;
  activePhysicalPageNumber: number | null;
  publicationCode?: string | null;
  editionCode?: string | null;
  dateFrom?: string | null;
  dateTo?: string | null;
  limit?: number;
  offset?: number;
}): SearchParamBuildResult | SearchParamBuildFailure {
  const trimmed = input.query.normalize('NFC').trim();
  if (!trimmed) {
    return {
      ok: false,
      error: {
        kind: 'empty_query',
        status: 400,
        errorCode: 'VALIDATION_ERROR',
        message: 'Enter a Marathi or English search term first.',
        canRetry: false,
      },
    };
  }

  const limit = Math.max(1, Math.min(Math.trunc(input.limit ?? DEFAULT_SEARCH_LIMIT), 100));
  const offset = Math.max(0, Math.trunc(input.offset ?? 0));

  if (input.scope === 'current_edition' || input.scope === 'current_page') {
    if (!input.activeEditionId) {
      return {
        ok: false,
        error: {
          kind: 'unexpected',
          status: 400,
          errorCode: 'NO_EDITION_SELECTED',
          message: 'Select an edition first, or switch search scope to Archive.',
          canRetry: false,
        },
      };
    }
    const params: NewspaperSearchParams = {
      q: trimmed,
      edition_id: input.activeEditionId,
      fuzzy: input.fuzzy === true,
      limit,
      offset,
    };
    if (input.scope === 'current_page' && input.activePhysicalPageNumber !== null) {
      params.physical_page_number = input.activePhysicalPageNumber;
    }
    return { ok: true, params };
  }

  // Archive scope
  const dFrom = input.dateFrom?.trim() || null;
  const dTo = input.dateTo?.trim() || null;
  if (dFrom && !isValidIsoDate(dFrom)) {
    return {
      ok: false,
      error: {
        kind: 'invalid_date_range',
        status: 400,
        errorCode: 'VALIDATION_ERROR',
        message: 'Invalid start date. Use YYYY-MM-DD format.',
        canRetry: false,
      },
    };
  }
  if (dTo && !isValidIsoDate(dTo)) {
    return {
      ok: false,
      error: {
        kind: 'invalid_date_range',
        status: 400,
        errorCode: 'VALIDATION_ERROR',
        message: 'Invalid end date. Use YYYY-MM-DD format.',
        canRetry: false,
      },
    };
  }
  if (dFrom && dTo) {
    const span = countInclusiveCalendarDays(dFrom, dTo);
    if (span === null || span < 0) {
      return {
        ok: false,
        error: {
          kind: 'invalid_date_range',
          status: 400,
          errorCode: 'VALIDATION_ERROR',
          message: 'Start date must be on or before end date.',
          canRetry: false,
        },
      };
    }
    if (span > MAX_ARCHIVE_WINDOW_DAYS) {
      return {
        ok: false,
        error: {
          kind: 'invalid_date_range',
          status: 400,
          errorCode: 'VALIDATION_ERROR',
          message: `Archive search range (${span} days) exceeds the ${MAX_ARCHIVE_WINDOW_DAYS}-day maximum.`,
          canRetry: false,
        },
      };
    }
  }

  const params: NewspaperSearchParams = {
    q: trimmed,
    fuzzy: input.fuzzy === true,
    limit,
    offset,
  };
  const archiveFilter = input.archiveFilter ?? 'all';
  if ((archiveFilter === 'publication' || archiveFilter === 'edition') && input.publicationCode?.trim()) {
    params.publication_code = input.publicationCode.trim();
  }
  if (archiveFilter === 'edition' && input.editionCode?.trim()) {
    params.edition_code = input.editionCode.trim();
  }
  if (dFrom) {
    params.date_from = dFrom;
  }
  if (dTo) {
    params.date_to = dTo;
  }
  return { ok: true, params };
}

/** Deduplicate search hits strictly by `page_id`, preserving backend ranking order. */
export function mergeSearchHitsUnique(
  existing: readonly NewspaperSearchHitDTO[],
  incoming: readonly NewspaperSearchHitDTO[]
): NewspaperSearchHitDTO[] {
  const seen = new Set<string>();
  const merged: NewspaperSearchHitDTO[] = [];
  for (const hit of existing) {
    if (!seen.has(hit.page_id)) {
      seen.add(hit.page_id);
      merged.push(hit);
    }
  }
  for (const hit of incoming) {
    if (!seen.has(hit.page_id)) {
      seen.add(hit.page_id);
      merged.push(hit);
    }
  }
  return merged;
}

/** Map API errors into actionable search-specific categories without swallowing mode errors. */
export function classifySearchError(err: unknown): NewspaperSearchError {
  if (err instanceof NewspaperClientError) {
    if (err.isAborted) {
      return {
        kind: 'aborted',
        status: 0,
        errorCode: err.errorCode,
        message: 'Search cancelled.',
        canRetry: false,
      };
    }
    if (err.errorCode === 'SEARCH_TIMEOUT' || err.isTimeout || err.status === 504) {
      return {
        kind: 'timeout',
        status: err.status,
        errorCode: err.errorCode,
        message:
          'Search timed out. Narrow the date range, pick a specific edition, or disable "Include similar spellings".',
        canRetry: true,
      };
    }
    if (err.status === 400 && err.errorCode === 'VALIDATION_ERROR') {
      return {
        kind: 'invalid_date_range',
        status: 400,
        errorCode: err.errorCode,
        message: err.message || 'Invalid search parameters or date range.',
        canRetry: false,
      };
    }
  }

  const base: NewspaperUiError = classifyNewspaperError(err);
  if (base.kind === 'aborted') {
    return {
      kind: 'aborted',
      status: 0,
      errorCode: base.errorCode,
      message: base.message,
      canRetry: false,
    };
  }
  if (base.kind === 'unauthenticated') {
    return {
      kind: 'unauthenticated',
      status: base.status,
      errorCode: base.errorCode,
      message: base.message,
      canRetry: true,
    };
  }
  if (base.kind === 'forbidden') {
    return {
      kind: 'forbidden',
      status: base.status,
      errorCode: base.errorCode,
      message: 'You are not authorized to search this resource or district edition.',
      canRetry: false,
    };
  }
  if (base.kind === 'unavailable') {
    return {
      kind: 'unavailable',
      status: base.status,
      errorCode: base.errorCode,
      message: 'Newspaper search service is temporarily unavailable.',
      canRetry: true,
    };
  }
  return {
    kind: 'unexpected',
    status: base.status,
    errorCode: base.errorCode,
    message: base.message,
    canRetry: base.canRetry,
  };
}

export type NewspaperSearchAction =
  | { type: 'SET_QUERY_INPUT'; value: string }
  | { type: 'SET_SCOPE'; scope: NewspaperSearchScope }
  | { type: 'SET_ARCHIVE_FILTER'; archiveFilter: NewspaperArchiveFilter }
  | { type: 'SET_FUZZY'; fuzzy: boolean }
  | { type: 'SET_DATE_FROM'; value: string }
  | { type: 'SET_DATE_TO'; value: string }
  | {
      type: 'SEARCH_START';
      query: string;
      scope: NewspaperSearchScope;
      archiveFilter: NewspaperArchiveFilter;
      fuzzy: boolean;
      editionId: string | null;
      physicalPageNumber: number | null;
      dateFrom: string | null;
      dateTo: string | null;
    }
  | { type: 'SEARCH_MORE_START' }
  | { type: 'SEARCH_SUCCESS'; response: NewspaperSearchResponseDTO; append: boolean }
  | { type: 'SEARCH_ERROR'; error: NewspaperSearchError }
  | { type: 'CLEAR_RESULTS' };

export function newspaperSearchReducer(
  state: NewspaperSearchState,
  action: NewspaperSearchAction
): NewspaperSearchState {
  switch (action.type) {
    case 'SET_QUERY_INPUT':
      return { ...state, queryInput: action.value };
    case 'SET_SCOPE':
      return { ...state, scope: action.scope, error: null };
    case 'SET_ARCHIVE_FILTER':
      return { ...state, archiveFilter: action.archiveFilter, error: null };
    case 'SET_FUZZY':
      return { ...state, fuzzy: action.fuzzy, error: null };
    case 'SET_DATE_FROM':
      return { ...state, dateFrom: action.value, error: null };
    case 'SET_DATE_TO':
      return { ...state, dateTo: action.value, error: null };
    case 'SEARCH_START':
      return {
        ...state,
        submittedQuery: action.query,
        submittedScope: action.scope,
        submittedArchiveFilter: action.archiveFilter,
        submittedFuzzy: action.fuzzy,
        submittedEditionId: action.editionId,
        submittedPhysicalPageNumber: action.physicalPageNumber,
        submittedDateFrom: action.dateFrom,
        submittedDateTo: action.dateTo,
        hasSearched: true,
        loading: true,
        loadingMore: false,
        error: null,
        hits: [],
        offset: 0,
        hasMore: false,
        fuzzyApplied: false,
        effectiveDateFrom: null,
        effectiveDateTo: null,
        queryNormalized: null,
      };
    case 'SEARCH_MORE_START':
      return {
        ...state,
        loadingMore: true,
        error: null,
      };
    case 'SEARCH_SUCCESS': {
      const nextHits = action.append
        ? mergeSearchHitsUnique(state.hits, action.response.hits)
        : mergeSearchHitsUnique([], action.response.hits);
      return {
        ...state,
        loading: false,
        loadingMore: false,
        error: null,
        hits: nextHits,
        limit: action.response.limit,
        offset: action.response.offset + action.response.hits.length,
        hasMore: action.response.has_more,
        fuzzyApplied: action.append
          ? state.fuzzyApplied || action.response.fuzzy_applied
          : action.response.fuzzy_applied,
        effectiveDateFrom: action.response.effective_date_from,
        effectiveDateTo: action.response.effective_date_to,
        queryNormalized: action.response.query_normalized,
      };
    }
    case 'SEARCH_ERROR':
      return {
        ...state,
        loading: false,
        loadingMore: false,
        error: action.error,
      };
    case 'CLEAR_RESULTS':
      return {
        ...state,
        submittedQuery: null,
        submittedScope: null,
        submittedArchiveFilter: 'all',
        submittedFuzzy: false,
        submittedEditionId: null,
        submittedPhysicalPageNumber: null,
        submittedDateFrom: null,
        submittedDateTo: null,
        hasSearched: false,
        loading: false,
        loadingMore: false,
        error: null,
        hits: [],
        offset: 0,
        hasMore: false,
        fuzzyApplied: false,
        effectiveDateFrom: null,
        effectiveDateTo: null,
        queryNormalized: null,
      };
  }
}
