/**
 * Typed frontend contracts matching Phase 4E FastAPI Newspaper endpoints
 * (`backend/src/eureka/newspaper/api_contracts.py` and `api_router.py`).
 *
 * Uses erasable-only TypeScript syntax (no enums or parameter properties) so
 * modules execute cleanly under Node `--experimental-strip-types` as well as Next.js.
 */

export const CANONICAL_PUBLICATION_CODES = [
  'lokmat',
  'loksatta',
  'maharashtratimes',
  'sakal',
  'lokmat_samachar',
] as const;

export type CanonicalPublicationCode = (typeof CANONICAL_PUBLICATION_CODES)[number];

/** Publication record returned by `GET /api/v1/newspaper/publications`. */
export interface NewspaperPublicationDTO {
  code: string;
  display_name: string;
  language: string;
  is_active: boolean;
}

/** Edition summary returned by `GET /api/v1/newspaper/editions` and inside edition detail. */
export interface NewspaperEditionSummaryDTO {
  edition_id: string;
  publication_code: string;
  publication_name: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  source_type: string;
  status: string;
  expected_page_count: number;
  regional_variant: string | null;
  supplement_label: string | null;
  completed_pages: number;
  failed_pages: number;
  pending_or_processing_pages: number;
  updated_at: string | null; // ISO-8601 datetime or null
}

/** Public-safe page metadata returned by `/pages` and `/pages/{page_id}`. */
export interface NewspaperPageMetadataDTO {
  page_id: string;
  edition_id: string;
  physical_page_number: number;
  printed_page_number: string | null;
  supplement_label: string | null;
  is_double_page_spread: boolean | null;
  status: string;
  image_available: boolean;
  image_sha256: string | null;
  preview_available?: boolean;
  preview_content_type?: string | null;
  ocr_text_available: boolean;
  extraction_method: string | null;
  ocr_engine: string | null;
  ocr_model_version: string | null;
  is_mock: boolean;
  /** Raw engine-reported score; NOT verified Marathi accuracy. */
  engine_confidence_score: number | null;
  /** Always false until human-verified ground truth approves accuracy. */
  accuracy_verified: boolean;
  attempt_count: number;
  error_summary: string | null;
}

/** Edition detail returned by `GET /api/v1/newspaper/editions/{edition_id}`. */
export interface NewspaperEditionDetailDTO {
  edition: NewspaperEditionSummaryDTO;
  pages: NewspaperPageMetadataDTO[];
}

/** Page text and provenance returned by `GET /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/text`. */
export interface NewspaperPageTextDTO {
  page_id: string;
  edition_id: string;
  publication_code: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  physical_page_number: number;
  printed_page_number: string | null;
  status: string;
  image_available: boolean;
  ocr_text_available: boolean;
  ocr_text: string | null;
  extraction_method: string | null;
  ocr_engine: string | null;
  ocr_model_version: string | null;
  is_mock: boolean;
  engine_confidence_score: number | null;
  accuracy_verified: boolean;
  error_summary: string | null;
}

/** Search hit returned inside `NewspaperSearchResponseDTO.hits`. */
export interface NewspaperSearchHitDTO {
  publication_code: string;
  publication_name: string;
  edition_id: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  page_id: string;
  physical_page_number: number;
  extraction_method: string | null;
  ocr_engine: string | null;
  ocr_model_version: string | null;
  is_mock: boolean;
  engine_confidence_score: number | null;
  accuracy_verified: boolean;
  snippet: string;
  match_mode: string;
  similarity_score: number;
  image_available: boolean;
}

/** Paginated search response returned by `GET /api/v1/newspaper/search`. */
export interface NewspaperSearchResponseDTO {
  query_normalized: string;
  count: number;
  limit: number;
  offset: number;
  has_more: boolean;
  fuzzy_applied: boolean;
  effective_date_from: string | null;
  effective_date_to: string | null;
  hits: NewspaperSearchHitDTO[];
}

/** Upload acceptance response returned by `POST /api/v1/newspaper/editions/upload` (202 or 200). */
export interface NewspaperUploadAcceptedDTO {
  edition_id: string;
  publication_code: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  status: string;
  original_sha256: string;
  page_count: number;
  jobs_enqueued: number;
  created: boolean;
  deduplicated: boolean;
}

/** Edition processing status returned by `GET /api/v1/newspaper/editions/{edition_id}/status`. */
export interface NewspaperProcessingStatusDTO {
  edition_id: string;
  publication_code: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  edition_status: string;
  expected_page_count: number;
  completed_pages: number;
  failed_pages: number;
  retry_eligible_pages: number;
  processing_pages: number;
  pending_or_queued_pages: number;
  images_ready_pages: number;
  mock_pages: number;
}

/** Retry response returned by `POST /api/v1/newspaper/editions/{edition_id}/pages/{page_id}/retry`. */
export interface NewspaperPageRetryResponseDTO {
  edition_id: string;
  page_id: string;
  physical_page_number: number;
  page_status: string;
  edition_status: string;
  requeued: boolean;
}

/** Structured user-safe error envelope returned by Newspaper proxy and backend. */
export interface NewspaperAPIErrorDTO {
  error_code: string;
  message: string;
  http_status: number;
}

/** Query parameters for `GET /api/newspaper/editions`. */
export interface NewspaperListEditionsParams {
  publication_code?: string | null;
  edition_code?: string | null;
  publish_date?: string | null;
  date_from?: string | null;
  date_to?: string | null;
  limit?: number;
  offset?: number;
}

/** Query parameters for `GET /api/newspaper/editions/{edition_id}/pages`. */
export interface NewspaperListPagesParams {
  limit?: number;
  offset?: number;
}

/** Query parameters for `GET /api/newspaper/search`. */
export interface NewspaperSearchParams {
  q: string;
  publication_code?: string | null;
  edition_code?: string | null;
  edition_id?: string | null;
  publish_date?: string | null;
  date_from?: string | null;
  date_to?: string | null;
  physical_page_number?: number | null;
  /** Defaults to backend exact-only matching; explicit `false` is preserved in query string. */
  fuzzy?: boolean;
  limit?: number;
  offset?: number;
}

/** Multipart payload accepted by `POST /api/newspaper/editions/upload`. */
export interface NewspaperUploadRequest {
  publication_code: string;
  publication_name: string;
  edition_code: string;
  publish_date: string; // YYYY-MM-DD
  file: Blob;
  filename: string;
  source_reference?: string | null;
  process_after?: string;
}

/** Upload result including HTTP status (`202` created or `200` idempotent duplicate). */
export interface NewspaperUploadResult {
  httpStatus: 200 | 202;
  data: NewspaperUploadAcceptedDTO;
}

export type NewspaperImageVariant = 'original' | 'preview';

/** Authenticated binary image retrieval result with verified response headers. */
export interface NewspaperPageImageResult {
  blob: Blob;
  contentType: string;
  contentLength: number | null;
  cacheControl: string | null;
  etag: string | null;
  sha256: string | null;
  xContentTypeOptions: string | null;
  physicalPageNumber: number | null;
  imageWidthPx: number | null;
  imageHeightPx: number | null;
  representation: NewspaperImageVariant;
  originalSha256: string | null;
  originalWidthPx: number | null;
  originalHeightPx: number | null;
  previewAvailable: boolean;
}

/** Structured transport/HTTP error raised by the Newspaper typed client. */
export class NewspaperClientError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly isAuthError: boolean;
  readonly isFeatureDisabled: boolean;
  readonly isTimeout: boolean;
  readonly isAborted: boolean;
  readonly isRetryable: boolean;

  constructor(options: {
    message: string;
    status: number;
    errorCode: string;
    isTimeout?: boolean;
    isAborted?: boolean;
    isRetryable?: boolean;
  }) {
    super(options.message);
    this.name = 'NewspaperClientError';
    this.status = options.status;
    this.errorCode = options.errorCode;
    this.isAuthError = options.status === 401 || options.status === 403;
    this.isFeatureDisabled = options.errorCode === 'FEATURE_DISABLED';
    this.isTimeout = options.isTimeout === true || options.errorCode === 'UPSTREAM_TIMEOUT' || options.errorCode === 'SEARCH_TIMEOUT';
    this.isAborted = options.isAborted === true || options.errorCode === 'REQUEST_ABORTED';
    this.isRetryable = options.isRetryable === true;
  }
}
