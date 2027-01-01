"""User-facing Pydantic v2 API contracts for future Newspaper endpoints (Phase 4D.3).

IMPORTANT:
- These contracts are UNREGISTERED / PROPOSED backend schemas prepared for Phase 5 integration.
- No FastAPI routes are registered in `eureka.api.main` during Phase 4D.3.
- Strictly excludes internal filesystem paths, storage object keys, raw payloads, worker IDs,
  claim tokens, credentials, tracebacks, private evidence JSON, and broker task internals.
- Explicitly distinguishes `physical_page_number` (PDF order) from optional `printed_page_number`,
  `supplement_label`, and `is_double_page_spread` (never fabricated when absent).
- Explicitly discloses that OCR `confidence` is an engine-reported score, NOT verified accuracy.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import List, Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class NewspaperOperationsDTO(BaseModel):
    can_manage: bool
    sftp_enabled: Optional[bool] = None
    last_sftp_receipt: Optional[datetime] = None
    last_upload: Optional[datetime] = None


class NewspaperPublicationDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    display_name: str
    language: str
    is_active: bool


class NewspaperEditionSummaryDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition_id: uuid.UUID
    publication_code: str
    publication_name: str
    edition_code: str
    publish_date: date
    source_type: str
    status: str
    expected_page_count: int
    regional_variant: Optional[str] = None
    supplement_label: Optional[str] = None
    completed_pages: int = 0
    failed_pages: int = 0
    pending_or_processing_pages: int = 0
    updated_at: Optional[datetime] = None


class NewspaperPageMetadataDTO(BaseModel):
    """Public-safe page metadata excluding storage keys, worker IDs, and claim tokens."""

    model_config = ConfigDict(extra="forbid")

    page_id: uuid.UUID
    edition_id: uuid.UUID
    physical_page_number: int = Field(ge=1)
    printed_page_number: Optional[str] = None
    supplement_label: Optional[str] = None
    is_double_page_spread: Optional[bool] = None
    status: str
    image_available: bool
    image_sha256: Optional[str] = None
    preview_available: bool = False
    preview_content_type: Optional[str] = None
    ocr_text_available: bool
    extraction_method: Optional[str] = None
    ocr_engine: Optional[str] = None
    ocr_model_version: Optional[str] = None
    is_mock: bool = False
    engine_confidence_score: Optional[float] = Field(
        default=None,
        description="Raw engine-reported score; NOT verified Marathi accuracy.",
    )
    accuracy_verified: bool = Field(
        default=False,
        description="Always false until human-verified ground truth evaluation approves accuracy.",
    )
    attempt_count: int = Field(ge=0)
    error_summary: Optional[str] = None


class NewspaperEditionDetailDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition: NewspaperEditionSummaryDTO
    pages: List[NewspaperPageMetadataDTO]


class NewspaperPageTextDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_id: uuid.UUID
    edition_id: uuid.UUID
    publication_code: str
    edition_code: str
    publish_date: date
    physical_page_number: int = Field(ge=1)
    printed_page_number: Optional[str] = None
    status: str
    image_available: bool
    ocr_text_available: bool
    ocr_text: Optional[str] = None
    extraction_method: Optional[str] = None
    ocr_engine: Optional[str] = None
    ocr_model_version: Optional[str] = None
    is_mock: bool = False
    engine_confidence_score: Optional[float] = None
    accuracy_verified: bool = False
    error_summary: Optional[str] = None


class NewspaperPageImagePayloadDTO(BaseModel):
    """In-memory binary response bundle returned by NewspaperReadService (no filesystem path)."""

    model_config = ConfigDict(extra="forbid")

    page_id: uuid.UUID
    edition_id: uuid.UUID
    physical_page_number: int = Field(ge=1)
    content_type: str
    sha256: str
    size_bytes: int = Field(ge=1)
    image_width_px: Optional[int] = Field(default=None, ge=1)
    image_height_px: Optional[int] = Field(default=None, ge=1)
    representation: str = "original"
    original_sha256: str = ""
    original_width_px: Optional[int] = Field(default=None, ge=1)
    original_height_px: Optional[int] = Field(default=None, ge=1)
    preview_available: bool = False
    content: bytes


class NewspaperSearchHitDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_code: str
    publication_name: str
    edition_id: uuid.UUID
    edition_code: str
    publish_date: date
    page_id: uuid.UUID
    physical_page_number: int = Field(ge=1)
    extraction_method: Optional[str] = None
    ocr_engine: Optional[str] = None
    ocr_model_version: Optional[str] = None
    is_mock: bool = False
    engine_confidence_score: Optional[float] = None
    accuracy_verified: bool = False
    snippet: str
    match_mode: str
    similarity_score: float = Field(ge=0.0, le=1.0)
    image_available: bool


class NewspaperSearchRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=256)
    publication_code: Optional[str] = Field(default=None, max_length=64)
    edition_code: Optional[str] = Field(default=None, max_length=64)
    edition_id: Optional[uuid.UUID] = None
    publish_date: Optional[date] = None
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    physical_page_number: Optional[int] = Field(default=None, ge=1, le=512)
    fuzzy: bool = False
    include_mock: bool = False
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10_000)


class NewspaperSearchResponseDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_normalized: str
    count: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)
    has_more: bool = False
    fuzzy_applied: bool = False
    effective_date_from: Optional[date] = None
    effective_date_to: Optional[date] = None
    hits: List[NewspaperSearchHitDTO]


class NewspaperUploadRequestDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_code: str = Field(min_length=1, max_length=64)
    publication_name: str = Field(min_length=1, max_length=255)
    edition_code: str = Field(min_length=1, max_length=64)
    publish_date: date
    filename: str = Field(min_length=1, max_length=255)
    payload: bytes = Field(min_length=1)
    process_after: Optional[AwareDatetime] = None
    source_reference: Optional[str] = Field(default=None, max_length=512)


class NewspaperUploadAcceptedDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition_id: uuid.UUID
    publication_code: str
    edition_code: str
    publish_date: date
    status: str
    original_sha256: str
    page_count: int = Field(ge=1)
    jobs_enqueued: int = Field(ge=0)
    created: bool
    deduplicated: bool


class NewspaperProcessingStatusDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition_id: uuid.UUID
    publication_code: str
    edition_code: str
    publish_date: date
    edition_status: str
    expected_page_count: int = Field(ge=1)
    completed_pages: int = Field(ge=0)
    failed_pages: int = Field(ge=0)
    retry_eligible_pages: int = Field(ge=0)
    processing_pages: int = Field(ge=0)
    pending_or_queued_pages: int = Field(ge=0)
    images_ready_pages: int = Field(ge=0)
    mock_pages: int = Field(ge=0)


class NewspaperPageRetryResponseDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    edition_id: uuid.UUID
    page_id: uuid.UUID
    physical_page_number: int = Field(ge=1)
    page_status: str
    edition_status: str
    requeued: bool


class NewspaperAPIErrorDTO(BaseModel):
    """Structured user-safe error envelope for future HTTP handlers."""

    model_config = ConfigDict(extra="forbid")

    error_code: str
    message: str
    http_status: int
