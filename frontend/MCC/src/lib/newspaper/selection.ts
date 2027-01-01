/**
 * Pure Newspaper selection state model, pagination helpers, calendar-date formatting,
 * error classification, and Phase 5C handoff derivation (Phase 5B).
 *
 * Uses erasable-only TypeScript syntax with zero React/DOM dependencies so all logic
 * executes cleanly in both Next.js and Node `--test` (via TypeScript transpilation).
 */

import { isValidIsoDate } from './config';
import { listEditions } from './client';
import type { NewspaperRequestOptions } from './client';
import { NewspaperClientError } from './types';
import type {
  NewspaperEditionDetailDTO,
  NewspaperEditionSummaryDTO,
  NewspaperPageMetadataDTO,
  NewspaperProcessingStatusDTO,
  NewspaperPublicationDTO,
} from './types';

export const DEFAULT_EDITIONS_PAGE_SIZE = 100;
export const DEFAULT_MAX_EDITIONS_PAGES = 5;

export type NewspaperErrorKind =
  | 'disabled_proxy'
  | 'disabled_backend'
  | 'unauthenticated'
  | 'forbidden'
  | 'not_found'
  | 'unavailable'
  | 'timeout'
  | 'unexpected'
  | 'aborted';

export interface NewspaperUiError {
  kind: NewspaperErrorKind;
  status: number;
  errorCode: string;
  message: string;
  canRetry: boolean;
}

export interface RegionalEditionOption {
  editionCode: string;
  label: string;
  regionalVariant: string | null;
  editionCount: number;
  latestPublishDate: string;
}

export type NewspaperImageOrientation = 'portrait' | 'landscape' | 'square';

/**
 * Clean handoff object prepared for Phase 5C (image viewer, OCR text, search)
 * and Phase 5D (manual clipping). Never fabricates missing metadata.
 */
export interface NewspaperPageHandoff {
  publicationCode: string;
  publicationName: string;
  regionalEditionCode: string;
  publishDate: string; // YYYY-MM-DD
  editionId: string;
  selectedPageId: string;
  physicalPageNumber: number;
  printedPageNumber: string | null;
  supplementLabel: string | null;
  isDoublePageSpread: boolean | null;
  imageAvailable: boolean;
  ocrTextAvailable: boolean;
  imageSha256: string | null;
  /** Obtained by Phase 5C from `X-Image-Width-Px` / `X-Image-Height-Px` response headers. */
  imageWidthPx: number | null;
  imageHeightPx: number | null;
  /** Derived strictly from positive pixel dimensions once Phase 5C fetches image headers. */
  imageOrientation: NewspaperImageOrientation | null;
  pageStatus: string;
  editionStatus: string;
  imagesReadyPages: number | null;
  extractionMethod: string | null;
  ocrEngine: string | null;
  ocrModelVersion: string | null;
  isMock: boolean;
  accuracyVerified: boolean;
}

/** Derive orientation strictly from positive pixel dimensions (never from container size). */
export function deriveImageOrientation(
  widthPx: number | null | undefined,
  heightPx: number | null | undefined
): NewspaperImageOrientation | null {
  if (
    typeof widthPx !== 'number' ||
    typeof heightPx !== 'number' ||
    !Number.isFinite(widthPx) ||
    !Number.isFinite(heightPx) ||
    widthPx <= 0 ||
    heightPx <= 0
  ) {
    return null;
  }
  if (widthPx > heightPx) {
    return 'landscape';
  }
  if (heightPx > widthPx) {
    return 'portrait';
  }
  return 'square';
}

/**
 * Merge image response header metadata (`X-Image-Width-Px`, `X-Image-Height-Px`, `ETag`)
 * into a Phase 5C handoff object without mutating or fabricating absent dimensions.
 */
export function applyImageMetadataToHandoff(
  handoff: NewspaperPageHandoff,
  meta: {
    imageWidthPx?: number | null;
    imageHeightPx?: number | null;
    sha256?: string | null;
  }
): NewspaperPageHandoff {
  const width =
    typeof meta.imageWidthPx === 'number' && Number.isFinite(meta.imageWidthPx) && meta.imageWidthPx > 0
      ? Math.trunc(meta.imageWidthPx)
      : handoff.imageWidthPx;
  const height =
    typeof meta.imageHeightPx === 'number' && Number.isFinite(meta.imageHeightPx) && meta.imageHeightPx > 0
      ? Math.trunc(meta.imageHeightPx)
      : handoff.imageHeightPx;
  return {
    ...handoff,
    imageWidthPx: width,
    imageHeightPx: height,
    imageOrientation: deriveImageOrientation(width, height),
    imageSha256: meta.sha256 ?? handoff.imageSha256,
  };
}

export interface NewspaperSelectionState {
  publications: NewspaperPublicationDTO[];
  publicationsLoading: boolean;
  publicationsError: NewspaperUiError | null;
  publicationsLoaded: boolean;

  selectedPublicationCode: string | null;

  editions: NewspaperEditionSummaryDTO[];
  editionsLoading: boolean;
  editionsError: NewspaperUiError | null;
  editionsLoaded: boolean;
  editionsTruncated: boolean;

  selectedEditionCode: string | null;
  /** Strict calendar date string (`YYYY-MM-DD`) — never timezone-shifted via Date. */
  selectedPublishDate: string | null;
  /** True when the user explicitly picked a date via the date input. */
  dateExplicitlySelected: boolean;
  dateLookupLoading: boolean;
  dateLookupError: NewspaperUiError | null;
  /** Tracks `"pub|region|date"` already queried so empty results never loop Effect 3. */
  lastDateLookupKey: string | null;

  activeEditionId: string | null;
  /** Target edition/page requested by clicking a search result (consumed once on DETAIL_LOAD_SUCCESS). */
  pendingTargetEditionId: string | null;
  pendingTargetPageId: string | null;
  editionDetail: NewspaperEditionDetailDTO | null;
  processingStatus: NewspaperProcessingStatusDTO | null;
  detailLoading: boolean;
  detailError: NewspaperUiError | null;

  pages: NewspaperPageMetadataDTO[];
  selectedPageId: string | null;
}

export function createInitialSelectionState(): NewspaperSelectionState {
  return {
    publications: [],
    publicationsLoading: false,
    publicationsError: null,
    publicationsLoaded: false,
    selectedPublicationCode: null,
    editions: [],
    editionsLoading: false,
    editionsError: null,
    editionsLoaded: false,
    editionsTruncated: false,
    selectedEditionCode: null,
    selectedPublishDate: null,
    dateExplicitlySelected: false,
    dateLookupLoading: false,
    dateLookupError: null,
    lastDateLookupKey: null,
    activeEditionId: null,
    pendingTargetEditionId: null,
    pendingTargetPageId: null,
    editionDetail: null,
    processingStatus: null,
    detailLoading: false,
    detailError: null,
    pages: [],
    selectedPageId: null,
  };
}

export type NewspaperSelectionAction =
  | { type: 'PUBLICATIONS_LOAD_START' }
  | { type: 'PUBLICATIONS_LOAD_SUCCESS'; publications: NewspaperPublicationDTO[] }
  | { type: 'PUBLICATIONS_LOAD_ERROR'; error: NewspaperUiError }
  | { type: 'SELECT_PUBLICATION'; publicationCode: string }
  | { type: 'EDITIONS_LOAD_START' }
  | {
      type: 'EDITIONS_LOAD_SUCCESS';
      publicationCode: string;
      editions: NewspaperEditionSummaryDTO[];
      truncated: boolean;
    }
  | { type: 'EDITIONS_LOAD_ERROR'; publicationCode: string; error: NewspaperUiError }
  | { type: 'SELECT_REGION'; editionCode: string }
  | { type: 'SELECT_DATE'; publishDate: string | null }
  | { type: 'DATE_LOOKUP_START'; publicationCode: string; publishDate: string }
  | {
      type: 'DATE_LOOKUP_SUCCESS';
      publicationCode: string;
      publishDate: string;
      matches: NewspaperEditionSummaryDTO[];
    }
  | {
      type: 'DATE_LOOKUP_ERROR';
      publicationCode: string;
      publishDate: string;
      error: NewspaperUiError;
    }
  | { type: 'DETAIL_LOAD_START'; editionId: string }
  | {
      type: 'DETAIL_LOAD_SUCCESS';
      editionId: string;
      detail: NewspaperEditionDetailDTO;
      processingStatus: NewspaperProcessingStatusDTO | null;
    }
  | { type: 'DETAIL_LOAD_ERROR'; editionId: string; error: NewspaperUiError }
  | { type: 'SELECT_PAGE'; pageId: string }
  | {
      type: 'NAVIGATE_TO_SEARCH_RESULT';
      publicationCode: string;
      editionCode: string;
      publishDate: string;
      editionId: string;
      pageId: string;
    };

const MONTHS_EN = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
] as const;

const MONTHS_MR = [
  'जानेवारी', 'फेब्रुवारी', 'मार्च', 'एप्रिल', 'मे', 'जून',
  'जुलै', 'ऑगस्ट', 'सप्टेंबर', 'ऑक्टोबर', 'नोव्हेंबर', 'डिसेंबर',
] as const;

/** Numeric physical page sort (1, 2, ..., 10, 11, 12 — never lexical). */
export function sortPagesNumerically(
  pages: readonly NewspaperPageMetadataDTO[]
): NewspaperPageMetadataDTO[] {
  return [...pages].sort(
    (a, b) => a.physical_page_number - b.physical_page_number || a.page_id.localeCompare(b.page_id)
  );
}

/** Format canonical `YYYY-MM-DD` without creating a timezone-dependent `Date`. */
export function formatDisplayDate(
  isoDate: string | null | undefined,
  language: 'en' | 'mr'
): string {
  if (!isoDate || !isValidIsoDate(isoDate)) {
    return isoDate || '—';
  }
  const [y, m, d] = isoDate.split('-').map(Number);
  const monthLabel = language === 'mr' ? MONTHS_MR[m - 1] : MONTHS_EN[m - 1];
  const dayStr = String(d).padStart(2, '0');
  return language === 'mr' ? `${dayStr} ${monthLabel} ${y}` : `${dayStr} ${monthLabel} ${y}`;
}

/** Human-friendly display label while preserving authoritative `edition_code`. */
export function formatRegionLabel(
  editionCode: string,
  regionalVariant?: string | null
): string {
  if (regionalVariant && regionalVariant.trim()) {
    return regionalVariant.trim();
  }
  return editionCode
    .split(/[-_]+/)
    .filter((part) => part.length > 0)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
    .join(' ');
}

/** Safe display label for any publication returned by the backend. */
export function getPublicationDisplayName(pub: NewspaperPublicationDTO): string {
  const name = pub.display_name?.trim();
  return name || pub.code;
}

/** Merge two edition lists uniquely by `edition_id`, sorted deterministically like backend. */
export function mergeEditionsUnique(
  existing: readonly NewspaperEditionSummaryDTO[],
  incoming: readonly NewspaperEditionSummaryDTO[]
): NewspaperEditionSummaryDTO[] {
  const byId = new Map<string, NewspaperEditionSummaryDTO>();
  for (const item of existing) {
    byId.set(item.edition_id, item);
  }
  for (const item of incoming) {
    byId.set(item.edition_id, item);
  }
  return [...byId.values()].sort((a, b) => {
    if (a.publish_date !== b.publish_date) {
      return a.publish_date > b.publish_date ? -1 : 1;
    }
    if (a.publication_code !== b.publication_code) {
      return a.publication_code.localeCompare(b.publication_code);
    }
    if (a.edition_code !== b.edition_code) {
      return a.edition_code.localeCompare(b.edition_code);
    }
    return a.edition_id.localeCompare(b.edition_id);
  });
}

/** Derive distinct regional edition choices strictly from actual backend edition rows. */
export function deriveRegionalEditions(
  editions: readonly NewspaperEditionSummaryDTO[]
): RegionalEditionOption[] {
  const map = new Map<string, RegionalEditionOption>();
  for (const ed of editions) {
    const existing = map.get(ed.edition_code);
    if (!existing) {
      map.set(ed.edition_code, {
        editionCode: ed.edition_code,
        label: formatRegionLabel(ed.edition_code, ed.regional_variant),
        regionalVariant: ed.regional_variant,
        editionCount: 1,
        latestPublishDate: ed.publish_date,
      });
    } else {
      existing.editionCount += 1;
      if (ed.publish_date > existing.latestPublishDate) {
        existing.latestPublishDate = ed.publish_date;
      }
      if (!existing.regionalVariant && ed.regional_variant) {
        existing.regionalVariant = ed.regional_variant;
        existing.label = formatRegionLabel(ed.edition_code, ed.regional_variant);
      }
    }
  }
  return [...map.values()].sort((a, b) => a.editionCode.localeCompare(b.editionCode));
}

/** Return unique available calendar dates (`YYYY-MM-DD`, newest first) for one region. */
export function deriveDatesForRegion(
  editions: readonly NewspaperEditionSummaryDTO[],
  editionCode: string | null
): string[] {
  const dates = new Set<string>();
  for (const ed of editions) {
    if (editionCode === null || ed.edition_code === editionCode) {
      dates.add(ed.publish_date);
    }
  }
  return [...dates].sort((a, b) => (a > b ? -1 : a < b ? 1 : 0));
}

/** Resolve exact matching edition without silently swapping date or region. */
export function resolveEditionForSelection(
  editions: readonly NewspaperEditionSummaryDTO[],
  editionCode: string | null,
  publishDate: string | null
): NewspaperEditionSummaryDTO | null {
  if (!editionCode || !publishDate) {
    return null;
  }
  return (
    editions.find(
      (ed) => ed.edition_code === editionCode && ed.publish_date === publishDate
    ) ?? null
  );
}

/** Preserve previous page only if it belongs to the newly loaded edition. */
export function resolvePageSelectionAfterEditionLoad(
  pages: readonly NewspaperPageMetadataDTO[],
  previousPageId: string | null
): string | null {
  if (pages.length === 0) {
    return null;
  }
  if (previousPageId && pages.some((p) => p.page_id === previousPageId)) {
    return previousPageId;
  }
  return pages[0].page_id;
}

/** Classify API errors into sanitized UI error kinds (zero stack traces or tokens). */
export function classifyNewspaperError(err: unknown): NewspaperUiError {
  if (err instanceof NewspaperClientError) {
    if (err.isAborted) {
      return {
        kind: 'aborted',
        status: 0,
        errorCode: err.errorCode,
        message: 'Request cancelled.',
        canRetry: false,
      };
    }
    if (err.isFeatureDisabled) {
      const isProxy = err.message.toLowerCase().includes('frontend integration');
      return {
        kind: isProxy ? 'disabled_proxy' : 'disabled_backend',
        status: err.status,
        errorCode: err.errorCode,
        message: isProxy
          ? 'Newspaper frontend proxy is disabled (NEWSPAPER_INTEGRATION_ENABLED=false).'
          : 'Newspaper backend pipeline is disabled (NEWSPAPER_PIPELINE_ENABLED=false).',
        canRetry: true,
      };
    }
    if (err.status === 401) {
      return {
        kind: 'unauthenticated',
        status: 401,
        errorCode: err.errorCode,
        message:
          err.errorCode === 'BACKEND_AUTH_UNAVAILABLE'
            ? 'Authenticated backend Newspaper session is not configured.'
            : 'Authentication is required to access Newspaper editions.',
        canRetry: true,
      };
    }
    if (err.status === 403) {
      return {
        kind: 'forbidden',
        status: 403,
        errorCode: err.errorCode,
        message: 'You are not authorized to view this Newspaper resource or district edition.',
        canRetry: false,
      };
    }
    if (err.errorCode === 'ASSET_UNAVAILABLE') {
      return {
        kind: 'not_found',
        status: err.status,
        errorCode: err.errorCode,
        message: 'Rendered page image is not yet available.',
        canRetry: true,
      };
    }
    if (err.errorCode === 'PREVIEW_UNAVAILABLE' || err.errorCode === 'PREVIEW_CORRUPT') {
      return {
        kind: 'not_found',
        status: err.status,
        errorCode: err.errorCode,
        message:
          err.errorCode === 'PREVIEW_CORRUPT'
            ? 'Preview image failed integrity verification. Load the original image instead.'
            : 'Preview image is not available for this page.',
        canRetry: false,
      };
    }
    if (err.status === 404) {
      return {
        kind: 'not_found',
        status: 404,
        errorCode: err.errorCode,
        message:
          'Requested Newspaper resource or endpoint was not found. If this occurs on Publications, verify NEWSPAPER_PIPELINE_ENABLED is enabled on the backend.',
        canRetry: false,
      };
    }
    if (err.isTimeout || err.status === 504) {
      return {
        kind: 'timeout',
        status: err.status,
        errorCode: err.errorCode,
        message: 'Newspaper service timed out. Please retry.',
        canRetry: true,
      };
    }
    if (err.status === 502 || err.status === 503 || err.status === 0) {
      return {
        kind: 'unavailable',
        status: err.status,
        errorCode: err.errorCode,
        message: 'Newspaper backend service is currently unavailable.',
        canRetry: true,
      };
    }
    return {
      kind: 'unexpected',
      status: err.status,
      errorCode: err.errorCode,
      message: err.message || 'Unable to load Newspaper data.',
      canRetry: true,
    };
  }

  return {
    kind: 'unexpected',
    status: 0,
    errorCode: 'UNEXPECTED_ERROR',
    message: 'Unexpected error while loading Newspaper data.',
    canRetry: true,
  };
}

/** Monotonic request tracker preventing stale async responses from overwriting newer selections. */
export interface RequestGuard {
  next: (channel: string) => number;
  isCurrent: (channel: string, id: number) => boolean;
  invalidate: (channel: string) => void;
}

export function createRequestGuard(): RequestGuard {
  const counters = new Map<string, number>();
  return {
    next(channel: string): number {
      const value = (counters.get(channel) ?? 0) + 1;
      counters.set(channel, value);
      return value;
    },
    isCurrent(channel: string, id: number): boolean {
      return counters.get(channel) === id;
    },
    invalidate(channel: string): void {
      counters.set(channel, (counters.get(channel) ?? 0) + 1);
    },
  };
}

/** Derive clean Phase 5C handoff metadata strictly from currently selected backend objects. */
export function buildPhase5CHandoff(
  state: NewspaperSelectionState
): NewspaperPageHandoff | null {
  if (!state.editionDetail || !state.selectedPageId) {
    return null;
  }
  const page = state.pages.find((p) => p.page_id === state.selectedPageId);
  if (!page || page.edition_id !== state.editionDetail.edition.edition_id) {
    return null;
  }
  const edition = state.editionDetail.edition;
  return {
    publicationCode: edition.publication_code,
    publicationName: edition.publication_name,
    regionalEditionCode: edition.edition_code,
    publishDate: edition.publish_date,
    editionId: edition.edition_id,
    selectedPageId: page.page_id,
    physicalPageNumber: page.physical_page_number,
    printedPageNumber: page.printed_page_number,
    supplementLabel: page.supplement_label ?? edition.supplement_label,
    isDoublePageSpread: page.is_double_page_spread,
    imageAvailable: page.image_available,
    ocrTextAvailable: page.ocr_text_available,
    imageSha256: page.image_sha256,
    imageWidthPx: null,
    imageHeightPx: null,
    imageOrientation: null,
    pageStatus: page.status,
    editionStatus: state.processingStatus?.edition_status ?? edition.status,
    imagesReadyPages: state.processingStatus?.images_ready_pages ?? null,
    extractionMethod: page.extraction_method,
    ocrEngine: page.ocr_engine,
    ocrModelVersion: page.ocr_model_version,
    isMock: page.is_mock,
    accuracyVerified: page.accuracy_verified,
  };
}

function clearEditionDetail(state: NewspaperSelectionState): NewspaperSelectionState {
  return {
    ...state,
    activeEditionId: null,
    pendingTargetEditionId: null,
    pendingTargetPageId: null,
    editionDetail: null,
    processingStatus: null,
    detailLoading: false,
    detailError: null,
    pages: [],
    selectedPageId: null,
  };
}

/** Predictable pure state transitions for publication -> edition -> date -> page navigation. */
export function newspaperSelectionReducer(
  state: NewspaperSelectionState,
  action: NewspaperSelectionAction
): NewspaperSelectionState {
  switch (action.type) {
    case 'PUBLICATIONS_LOAD_START':
      return {
        ...state,
        publicationsLoading: true,
        publicationsError: null,
      };

    case 'PUBLICATIONS_LOAD_SUCCESS': {
      const pubs = action.publications;
      const keepExisting =
        state.selectedPublicationCode !== null &&
        pubs.some((p) => p.code === state.selectedPublicationCode);
      const nextPubCode = keepExisting
        ? state.selectedPublicationCode
        : pubs.length > 0
          ? pubs[0].code
          : null;
      const changed = nextPubCode !== state.selectedPublicationCode;
      const base: NewspaperSelectionState = {
        ...state,
        publications: pubs,
        publicationsLoading: false,
        publicationsError: null,
        publicationsLoaded: true,
        selectedPublicationCode: nextPubCode,
      };
      if (!changed) {
        return base;
      }
      return {
        ...clearEditionDetail(base),
        editions: [],
        editionsLoading: nextPubCode !== null,
        editionsError: null,
        editionsLoaded: false,
        editionsTruncated: false,
        selectedEditionCode: null,
        selectedPublishDate: null,
        dateExplicitlySelected: false,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey: null,
      };
    }

    case 'PUBLICATIONS_LOAD_ERROR':
      return {
        ...state,
        publicationsLoading: false,
        publicationsError: action.error,
        publicationsLoaded: true,
      };

    case 'SELECT_PUBLICATION': {
      if (action.publicationCode === state.selectedPublicationCode) {
        return state;
      }
      const exists = state.publications.some((p) => p.code === action.publicationCode);
      if (!exists) {
        return state;
      }
      return {
        ...clearEditionDetail(state),
        selectedPublicationCode: action.publicationCode,
        editions: [],
        editionsLoading: true,
        editionsError: null,
        editionsLoaded: false,
        editionsTruncated: false,
        selectedEditionCode: null,
        selectedPublishDate: null,
        dateExplicitlySelected: false,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey: null,
      };
    }

    case 'EDITIONS_LOAD_START':
      return {
        ...state,
        editionsLoading: true,
        editionsError: null,
        dateLookupError: null,
        lastDateLookupKey: null,
      };

    case 'EDITIONS_LOAD_SUCCESS': {
      if (action.publicationCode !== state.selectedPublicationCode) {
        return state;
      }
      const merged = mergeEditionsUnique([], action.editions);
      const hasPinnedTarget =
        state.pendingTargetEditionId !== null &&
        state.activeEditionId === state.pendingTargetEditionId;

      if (merged.length === 0) {
        if (hasPinnedTarget) {
          return {
            ...state,
            editions: [],
            editionsLoading: false,
            editionsError: null,
            editionsLoaded: true,
            editionsTruncated: action.truncated,
            dateLookupLoading: false,
            dateLookupError: null,
          };
        }
        return {
          ...clearEditionDetail(state),
          editions: [],
          editionsLoading: false,
          editionsError: null,
          editionsLoaded: true,
          editionsTruncated: action.truncated,
          selectedEditionCode: null,
          selectedPublishDate: state.dateExplicitlySelected ? state.selectedPublishDate : null,
          dateLookupLoading: false,
          dateLookupError: null,
          lastDateLookupKey: null,
        };
      }

      if (hasPinnedTarget) {
        return {
          ...state,
          editions: merged,
          editionsLoading: false,
          editionsError: null,
          editionsLoaded: true,
          editionsTruncated: action.truncated,
          dateLookupLoading: false,
          dateLookupError: null,
        };
      }

      const regions = deriveRegionalEditions(merged);
      const keepRegion =
        state.selectedEditionCode !== null &&
        regions.some((r) => r.editionCode === state.selectedEditionCode);
      const nextRegion = keepRegion ? state.selectedEditionCode : merged[0].edition_code;

      let nextDate = state.selectedPublishDate;
      if (state.dateExplicitlySelected && state.selectedPublishDate) {
        // Preserve explicit user-selected calendar date verbatim.
        nextDate = state.selectedPublishDate;
      } else {
        const regionDates = deriveDatesForRegion(merged, nextRegion);
        const keepDate = nextDate !== null && regionDates.includes(nextDate);
        nextDate = keepDate ? nextDate : regionDates[0] ?? null;
      }

      const matched = resolveEditionForSelection(merged, nextRegion, nextDate);
      const nextEditionId = matched ? matched.edition_id : null;
      const editionChanged = nextEditionId !== state.activeEditionId;

      const updated: NewspaperSelectionState = {
        ...state,
        editions: merged,
        editionsLoading: false,
        editionsError: null,
        editionsLoaded: true,
        editionsTruncated: action.truncated,
        selectedEditionCode: nextRegion,
        selectedPublishDate: nextDate,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey: null,
      };
      if (editionChanged) {
        return {
          ...clearEditionDetail(updated),
          activeEditionId: nextEditionId,
        };
      }
      return updated;
    }

    case 'EDITIONS_LOAD_ERROR':
      if (action.publicationCode !== state.selectedPublicationCode) {
        return state;
      }
      return {
        ...clearEditionDetail(state),
        editions: [],
        editionsLoading: false,
        editionsError: action.error,
        editionsLoaded: true,
        editionsTruncated: false,
        dateLookupLoading: false,
      };

    case 'SELECT_REGION': {
      const regions = deriveRegionalEditions(state.editions);
      if (!regions.some((r) => r.editionCode === action.editionCode)) {
        return state;
      }
      if (action.editionCode === state.selectedEditionCode) {
        return state;
      }

      let nextDate = state.selectedPublishDate;
      if (!state.dateExplicitlySelected) {
        const regionDates = deriveDatesForRegion(state.editions, action.editionCode);
        if (!nextDate || !regionDates.includes(nextDate)) {
          nextDate = regionDates[0] ?? null;
        }
      }
      const matched = resolveEditionForSelection(state.editions, action.editionCode, nextDate);
      const nextEditionId = matched ? matched.edition_id : null;
      const updated: NewspaperSelectionState = {
        ...state,
        selectedEditionCode: action.editionCode,
        selectedPublishDate: nextDate,
        dateLookupError: null,
        lastDateLookupKey: null,
      };
      if (nextEditionId !== state.activeEditionId) {
        return {
          ...clearEditionDetail(updated),
          activeEditionId: nextEditionId,
        };
      }
      return updated;
    }

    case 'SELECT_DATE': {
      const raw = action.publishDate ? action.publishDate.trim() : null;
      if (raw && !isValidIsoDate(raw)) {
        return state;
      }
      if (raw === null) {
        const regionDates = deriveDatesForRegion(state.editions, state.selectedEditionCode);
        const fallbackDate = regionDates[0] ?? null;
        const matched = resolveEditionForSelection(
          state.editions,
          state.selectedEditionCode,
          fallbackDate
        );
        const updated: NewspaperSelectionState = {
          ...state,
          selectedPublishDate: fallbackDate,
          dateExplicitlySelected: false,
          dateLookupLoading: false,
          dateLookupError: null,
          lastDateLookupKey: null,
        };
        const nextEditionId = matched ? matched.edition_id : null;
        return nextEditionId !== state.activeEditionId
          ? { ...clearEditionDetail(updated), activeEditionId: nextEditionId }
          : updated;
      }

      const matched = resolveEditionForSelection(state.editions, state.selectedEditionCode, raw);
      const nextEditionId = matched ? matched.edition_id : null;
      const updated: NewspaperSelectionState = {
        ...state,
        selectedPublishDate: raw,
        dateExplicitlySelected: true,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey:
          raw === state.selectedPublishDate ? state.lastDateLookupKey : null,
      };
      if (nextEditionId !== state.activeEditionId) {
        return {
          ...clearEditionDetail(updated),
          activeEditionId: nextEditionId,
        };
      }
      return updated;
    }

    case 'DATE_LOOKUP_START':
      if (
        action.publicationCode !== state.selectedPublicationCode ||
        action.publishDate !== state.selectedPublishDate
      ) {
        return state;
      }
      return {
        ...state,
        dateLookupLoading: true,
        dateLookupError: null,
      };

    case 'DATE_LOOKUP_SUCCESS': {
      if (
        action.publicationCode !== state.selectedPublicationCode ||
        action.publishDate !== state.selectedPublishDate
      ) {
        return state;
      }
      const lookupKey = `${action.publicationCode}|${state.editionsTruncated ? '*' : (state.selectedEditionCode ?? '*')}|${action.publishDate}`;
      // Preserve existing `editions` array reference when backend returns 0 matches
      // so React effects depending on `state.editions` never re-trigger infinitely.
      const merged =
        action.matches.length === 0
          ? state.editions
          : mergeEditionsUnique(state.editions, action.matches);
      const matched = resolveEditionForSelection(
        merged,
        state.selectedEditionCode,
        action.publishDate
      );
      const nextEditionId = matched ? matched.edition_id : null;
      const updated: NewspaperSelectionState = {
        ...state,
        editions: merged,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey: lookupKey,
      };
      if (nextEditionId !== state.activeEditionId) {
        return {
          ...clearEditionDetail(updated),
          activeEditionId: nextEditionId,
        };
      }
      return updated;
    }

    case 'DATE_LOOKUP_ERROR':
      if (
        action.publicationCode !== state.selectedPublicationCode ||
        action.publishDate !== state.selectedPublishDate
      ) {
        return state;
      }
      return {
        ...state,
        dateLookupLoading: false,
        dateLookupError: action.error,
        lastDateLookupKey: `${action.publicationCode}|${state.editionsTruncated ? '*' : (state.selectedEditionCode ?? '*')}|${action.publishDate}`,
      };

    case 'DETAIL_LOAD_START':
      if (action.editionId !== state.activeEditionId) {
        return state;
      }
      return {
        ...state,
        detailLoading: true,
        detailError: null,
      };

    case 'DETAIL_LOAD_SUCCESS': {
      if (action.editionId !== state.activeEditionId) {
        return state;
      }
      const orderedPages = sortPagesNumerically(action.detail.pages);
      const isPendingTarget = state.pendingTargetEditionId === action.editionId;
      const preferredPageId = isPendingTarget
        ? state.pendingTargetPageId
        : state.editionDetail?.edition.edition_id === action.editionId
          ? state.selectedPageId
          : null;
      const nextPageId = resolvePageSelectionAfterEditionLoad(orderedPages, preferredPageId);
      const editionSummary = action.detail.edition;
      const mergedEditions = state.editions.some((e) => e.edition_id === editionSummary.edition_id)
        ? state.editions
        : mergeEditionsUnique(state.editions, [editionSummary]);
      return {
        ...state,
        editions: mergedEditions,
        editionDetail: {
          edition: editionSummary,
          pages: orderedPages,
        },
        pendingTargetEditionId: isPendingTarget ? null : state.pendingTargetEditionId,
        pendingTargetPageId: isPendingTarget ? null : state.pendingTargetPageId,
        processingStatus: action.processingStatus,
        detailLoading: false,
        detailError: null,
        pages: orderedPages,
        selectedPageId: nextPageId,
      };
    }

    case 'DETAIL_LOAD_ERROR':
      if (action.editionId !== state.activeEditionId) {
        return state;
      }
      return {
        ...state,
        pendingTargetEditionId: null,
        pendingTargetPageId: null,
        editionDetail: null,
        processingStatus: null,
        detailLoading: false,
        detailError: action.error,
        pages: [],
        selectedPageId: null,
      };

    case 'SELECT_PAGE': {
      if (!state.pages.some((p) => p.page_id === action.pageId)) {
        return state;
      }
      return {
        ...state,
        pendingTargetEditionId: null,
        pendingTargetPageId: null,
        selectedPageId: action.pageId,
      };
    }

    case 'NAVIGATE_TO_SEARCH_RESULT': {
      // Same edition already loaded: switch page directly without re-fetching edition details.
      if (
        state.editionDetail?.edition.edition_id === action.editionId &&
        state.pages.some((p) => p.page_id === action.pageId)
      ) {
        return {
          ...state,
          selectedPublicationCode: action.publicationCode,
          selectedEditionCode: action.editionCode,
          selectedPublishDate: action.publishDate,
          dateExplicitlySelected: true,
          pendingTargetEditionId: null,
          pendingTargetPageId: null,
          selectedPageId: action.pageId,
        };
      }

      const pubChanged = action.publicationCode !== state.selectedPublicationCode;
      return {
        ...clearEditionDetail(state),
        selectedPublicationCode: action.publicationCode,
        editions: pubChanged ? [] : state.editions,
        editionsLoading: pubChanged ? true : state.editionsLoading,
        editionsError: null,
        editionsLoaded: pubChanged ? false : state.editionsLoaded,
        editionsTruncated: pubChanged ? false : state.editionsTruncated,
        selectedEditionCode: action.editionCode,
        selectedPublishDate: action.publishDate,
        dateExplicitlySelected: true,
        dateLookupLoading: false,
        dateLookupError: null,
        lastDateLookupKey: `${action.publicationCode}|${action.editionCode}|${action.publishDate}`,
        activeEditionId: action.editionId,
        pendingTargetEditionId: action.editionId,
        pendingTargetPageId: action.pageId,
        detailLoading: true,
      };
    }
  }
}

export interface PaginatedEditionsResult {
  editions: NewspaperEditionSummaryDTO[];
  truncated: boolean;
  pagesFetched: number;
}

/**
 * Fetch authorized editions in bounded batches (`limit <= 100`) instead of assuming
 * a single response page covers all regional editions and dates.
 */
export async function fetchAuthorizedEditionsPagewise(
  params: { publication_code: string; edition_code?: string; publish_date?: string },
  options?: NewspaperRequestOptions & {
    pageSize?: number;
    maxPages?: number;
    listEditionsImpl?: typeof listEditions;
  }
): Promise<PaginatedEditionsResult> {
  const listFn = options?.listEditionsImpl ?? listEditions;
  const pageSize = Math.max(1, Math.min(options?.pageSize ?? DEFAULT_EDITIONS_PAGE_SIZE, 100));
  const maxPages = Math.max(1, Math.min(options?.maxPages ?? DEFAULT_MAX_EDITIONS_PAGES, 10));

  let collected: NewspaperEditionSummaryDTO[] = [];
  let pagesFetched = 0;
  let lastBatchLength = 0;

  for (let pageIndex = 0; pageIndex < maxPages; pageIndex += 1) {
    const offset = pageIndex * pageSize;
    const batch = await listFn(
      {
        publication_code: params.publication_code,
        edition_code: params.edition_code,
        publish_date: params.publish_date,
        limit: pageSize,
        offset,
      },
      options
    );
    pagesFetched += 1;
    lastBatchLength = batch.length;
    collected = mergeEditionsUnique(collected, batch);
    if (batch.length < pageSize) {
      return { editions: collected, truncated: false, pagesFetched };
    }
  }

  return {
    editions: collected,
    truncated: lastBatchLength === pageSize,
    pagesFetched,
  };
}
