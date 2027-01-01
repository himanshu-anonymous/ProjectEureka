"""Authenticated, feature-gated FastAPI router for the Newspaper subsystem (Phase 4E).

Design invariants:
- Reuses existing `eureka.api.auth.get_current_user` dependency read-only (zero shared auth edits).
- Uses regular `def` route handlers so synchronous SQLAlchemy sessions (`sync_db_context`) and
  private filesystem reads execute safely inside FastAPI/AnyIO's threadpool without blocking the
  async event loop.
- Does NOT initialize OCR engines or import heavy GPU/PDF libraries on router import/startup.
- Never exposes `include_mock`, internal worker diagnostics, storage keys, filesystem paths,
  claim tokens, raw evidence JSON, or exception traces over ordinary user-facing HTTP routes.
- Registers static `/editions/upload` strictly before dynamic `/editions/{edition_id}`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Generator, List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from eureka.api.auth import TokenData, get_current_user
from eureka.core.config import Settings, get_settings
from eureka.core.database import sync_db_context
from eureka.newspaper.api_contracts import (
    NewspaperOperationsDTO,
    NewspaperAPIErrorDTO,
    NewspaperEditionDetailDTO,
    NewspaperEditionSummaryDTO,
    NewspaperPageMetadataDTO,
    NewspaperPageRetryResponseDTO,
    NewspaperPageTextDTO,
    NewspaperProcessingStatusDTO,
    NewspaperPublicationDTO,
    NewspaperSearchRequestDTO,
    NewspaperSearchResponseDTO,
    NewspaperUploadAcceptedDTO,
    NewspaperUploadRequestDTO,
)
from eureka.newspaper.api_service import NewspaperReadService, NewspaperServiceError
from eureka.newspaper.storage import LocalNewspaperStorage, NewspaperStorageError
from eureka.newspaper.validators import DEFAULT_MAX_UPLOAD_BYTES

UPLOAD_CHUNK_BYTES = 64 * 1024

router = APIRouter(prefix="/api/v1/newspaper", tags=["Newspaper"])


def get_newspaper_settings() -> Settings:
    """Resolve current Newspaper settings (overridable in isolated HTTP tests)."""
    return get_settings()


def get_newspaper_db() -> Generator[Session, None, None]:
    """Yield a short-lived synchronous DB session with automatic commit/rollback/close."""
    with sync_db_context() as session:
        yield session


def get_newspaper_storage(
    settings: Settings = Depends(get_newspaper_settings),
) -> LocalNewspaperStorage:
    """Return configured private LocalNewspaperStorage instance."""
    return LocalNewspaperStorage.from_settings(settings, require_feature_enabled=True)


def get_newspaper_service(
    settings: Settings = Depends(get_newspaper_settings),
) -> NewspaperReadService:
    """Return NewspaperReadService bound to active request settings."""
    return NewspaperReadService(settings=settings)


def _error_response(error_code: str, message: str, http_status: int) -> JSONResponse:
    body = NewspaperAPIErrorDTO(
        error_code=error_code,
        message=message,
        http_status=http_status,
    ).model_dump()
    return JSONResponse(status_code=http_status, content=body)


def _handle_service_error(exc: NewspaperServiceError) -> JSONResponse:
    return _error_response(exc.error_code, str(exc), exc.http_status)


def _read_bounded_upload(file_obj: UploadFile, *, max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES) -> bytes:
    """Stream UploadFile in fixed chunks and abort immediately if size exceeds max_bytes."""
    chunks: List[bytes] = []
    total = 0
    stream = file_obj.file
    while True:
        chunk = stream.read(UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise NewspaperServiceError(
                f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes).",
                error_code="PAYLOAD_TOO_LARGE",
                http_status=413,
            )
        chunks.append(chunk)
    if total == 0:
        raise NewspaperServiceError(
            "Uploaded file cannot be empty.",
            error_code="VALIDATION_ERROR",
            http_status=status.HTTP_400_BAD_REQUEST,
        )
    return b"".join(chunks)


@router.get("/operations", response_model=NewspaperOperationsDTO, response_model_exclude_none=True)
def operations_endpoint(
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        return service.operations(session, current_user)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)


@router.get(
    "/publications",
    response_model=List[NewspaperPublicationDTO],
    operation_id="newspaper_list_publications",
    summary="List active newspaper publications",
)
def list_publications_endpoint(
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        return service.list_publications(session, current_user)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving publications.", 500)


@router.get(
    "/editions",
    response_model=List[NewspaperEditionSummaryDTO],
    operation_id="newspaper_list_editions",
    summary="List authorized newspaper editions",
)
def list_editions_endpoint(
    publication_code: Optional[str] = Query(default=None, max_length=64),
    edition_code: Optional[str] = Query(default=None, max_length=64),
    publish_date: Optional[date] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    eff_from = publish_date if publish_date is not None else date_from
    eff_to = publish_date if publish_date is not None else date_to
    try:
        return service.list_editions(
            session,
            current_user,
            publication_code=publication_code,
            edition_code=edition_code,
            date_from=eff_from,
            date_to=eff_to,
            limit=limit,
            offset=offset,
        )
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving editions.", 500)


@router.get(
    "/search",
    response_model=NewspaperSearchResponseDTO,
    operation_id="newspaper_search_content",
    summary="Search authorized newspaper OCR text (exact-first default, opt-in fuzzy)",
)
def search_content_endpoint(
    q: str = Query(..., min_length=1, max_length=256, description="Search query (Marathi, English, or mixed)."),
    publication_code: Optional[str] = Query(default=None, max_length=64),
    edition_code: Optional[str] = Query(default=None, max_length=64),
    edition_id: Optional[uuid.UUID] = Query(default=None),
    publish_date: Optional[date] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    physical_page_number: Optional[int] = Query(default=None, ge=1, le=512),
    fuzzy: bool = Query(default=False, description="Opt-in pg_trgm fuzzy matching (bounded date window)."),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    req = NewspaperSearchRequestDTO(
        query=q,
        publication_code=publication_code,
        edition_code=edition_code,
        edition_id=edition_id,
        publish_date=publish_date,
        date_from=date_from,
        date_to=date_to,
        physical_page_number=physical_page_number,
        fuzzy=fuzzy,
        include_mock=False,  # Ordinary user-facing HTTP search never exposes mock OCR output.
        limit=limit,
        offset=offset,
    )
    try:
        return service.search_content(session, current_user, req)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error searching newspapers.", 500)


# Static `/editions/upload` MUST be registered before dynamic `/editions/{edition_id}`.
@router.post(
    "/editions/upload",
    response_model=NewspaperUploadAcceptedDTO,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="newspaper_upload_edition",
    summary="Accept an authorized PDF or ZIP newspaper edition for async processing",
)
def upload_edition_endpoint(
    publication_code: str = Form(..., min_length=1, max_length=64),
    publication_name: str = Form(..., min_length=1, max_length=255),
    edition_code: str = Form(..., min_length=1, max_length=64),
    publish_date: date = Form(...),
    source_reference: Optional[str] = Form(default=None, max_length=512),
    process_after: Optional[str] = Form(default=None, max_length=40),
    file: UploadFile = File(...),
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    settings: Settings = Depends(get_newspaper_settings),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        if not settings.NEWSPAPER_PIPELINE_ENABLED:
            return _error_response("FEATURE_DISABLED", "Newspaper pipeline is disabled.", 503)
        # Authorize upload BEFORE reading multipart payload bytes into memory.
        from eureka.newspaper.authorization import NewspaperAuthError, NewspaperOperation, authorize_operation

        try:
            authorize_operation(current_user, NewspaperOperation.UPLOAD_EDITION)
        except NewspaperAuthError as exc:
            code = 401 if exc.error_code == "UNAUTHORIZED" else 403
            return _error_response(exc.error_code, str(exc), code)

        payload = _read_bounded_upload(file, max_bytes=DEFAULT_MAX_UPLOAD_BYTES)
        storage = LocalNewspaperStorage.from_settings(settings, require_feature_enabled=True)
        scheduled_at = None
        if process_after:
            try:
                scheduled_at = datetime.fromisoformat(process_after)
                if scheduled_at.utcoffset() is None:
                    raise ValueError("timezone required")
            except ValueError:
                return _error_response("VALIDATION_ERROR", "process_after must be an ISO timestamp with timezone.", 400)
        req = NewspaperUploadRequestDTO(
            publication_code=publication_code,
            publication_name=publication_name,
            edition_code=edition_code,
            publish_date=publish_date,
            filename=file.filename or "",
            payload=payload,
            source_reference=source_reference,
            process_after=scheduled_at,
        )
        dto = service.upload_edition(
            session,
            storage,
            current_user,
            req,
            strict_publication_code=True,
        )
        http_code = status.HTTP_202_ACCEPTED if dto.created else status.HTTP_200_OK
        return JSONResponse(status_code=http_code, content=dto.model_dump(mode="json"))
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except NewspaperStorageError:
        return _error_response("STORAGE_ERROR", "Private newspaper storage is unavailable.", 503)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error accepting edition upload.", 500)


def _optional_newspaper_storage(settings: Settings) -> Optional[LocalNewspaperStorage]:
    """Best-effort storage handle for stat-only preview availability flags on metadata routes."""
    try:
        return LocalNewspaperStorage.from_settings(settings, require_feature_enabled=True)
    except NewspaperStorageError:
        return None


@router.get(
    "/editions/{edition_id}",
    response_model=NewspaperEditionDetailDTO,
    operation_id="newspaper_get_edition_detail",
    summary="Get edition metadata and ordered page summaries",
)
def get_edition_detail_endpoint(
    edition_id: uuid.UUID,
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    settings: Settings = Depends(get_newspaper_settings),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        storage = _optional_newspaper_storage(settings)
        return service.get_edition_detail(session, current_user, edition_id, storage=storage)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving edition.", 500)


@router.get(
    "/editions/{edition_id}/status",
    response_model=NewspaperProcessingStatusDTO,
    operation_id="newspaper_get_processing_status",
    summary="Get edition and page-level processing progress",
)
def get_processing_status_endpoint(
    edition_id: uuid.UUID,
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        return service.get_processing_status(session, current_user, edition_id)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving processing status.", 500)


@router.get(
    "/editions/{edition_id}/pages",
    response_model=List[NewspaperPageMetadataDTO],
    operation_id="newspaper_list_edition_pages",
    summary="List ordered physical pages for an edition",
)
def list_edition_pages_endpoint(
    edition_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10_000),
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    settings: Settings = Depends(get_newspaper_settings),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        storage = _optional_newspaper_storage(settings)
        return service.list_edition_pages(
            session, current_user, edition_id, limit=limit, offset=offset, storage=storage
        )
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving edition pages.", 500)


@router.get(
    "/editions/{edition_id}/pages/{page_id}",
    response_model=NewspaperPageMetadataDTO,
    operation_id="newspaper_get_page_metadata",
    summary="Get metadata for one newspaper page",
)
def get_page_metadata_endpoint(
    edition_id: uuid.UUID,
    page_id: uuid.UUID,
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    settings: Settings = Depends(get_newspaper_settings),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        storage = _optional_newspaper_storage(settings)
        return service.get_page_metadata(session, current_user, edition_id, page_id, storage=storage)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving page metadata.", 500)


@router.get(
    "/editions/{edition_id}/pages/{page_id}/image",
    operation_id="newspaper_get_page_image",
    summary="Retrieve authenticated rendered newspaper page image (original or preview variant)",
)
def get_page_image_endpoint(
    edition_id: uuid.UUID,
    page_id: uuid.UUID,
    variant: str = Query(default="original", description="Image variant: 'original' or 'preview'."),
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    storage: LocalNewspaperStorage = Depends(get_newspaper_storage),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        img = service.get_page_image(
            session, storage, current_user, edition_id, page_id, variant=variant
        )
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except NewspaperStorageError:
        return _error_response("STORAGE_ERROR", "Private newspaper storage is unavailable.", 503)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving page image.", 500)

    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "ETag": f'"{img.sha256}"',
        "Content-Length": str(img.size_bytes),
        "X-Physical-Page-Number": str(img.physical_page_number),
        "X-Image-Representation": img.representation,
        "X-Preview-Available": "true" if img.preview_available else "false",
    }
    if img.original_sha256:
        headers["X-Original-Image-Sha256"] = img.original_sha256
    if img.image_width_px is not None:
        headers["X-Image-Width-Px"] = str(img.image_width_px)
    if img.image_height_px is not None:
        headers["X-Image-Height-Px"] = str(img.image_height_px)
    if img.original_width_px is not None:
        headers["X-Original-Image-Width-Px"] = str(img.original_width_px)
    if img.original_height_px is not None:
        headers["X-Original-Image-Height-Px"] = str(img.original_height_px)
    return Response(content=img.content, media_type=img.content_type, headers=headers)


@router.get(
    "/editions/{edition_id}/pages/{page_id}/text",
    response_model=NewspaperPageTextDTO,
    operation_id="newspaper_get_page_text",
    summary="Retrieve extracted text and provenance for one newspaper page",
)
def get_page_text_endpoint(
    edition_id: uuid.UUID,
    page_id: uuid.UUID,
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        return service.get_page_text(session, current_user, edition_id, page_id, include_mock=False)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrieving page text.", 500)


@router.post(
    "/editions/{edition_id}/pages/{page_id}/retry",
    response_model=NewspaperPageRetryResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="newspaper_retry_failed_page",
    summary="Requeue one eligible failed newspaper page without reacquiring the edition",
)
def retry_failed_page_endpoint(
    edition_id: uuid.UUID,
    page_id: uuid.UUID,
    current_user: TokenData = Depends(get_current_user),
    session: Session = Depends(get_newspaper_db),
    service: NewspaperReadService = Depends(get_newspaper_service),
):
    try:
        return service.retry_failed_page(session, current_user, edition_id, page_id)
    except NewspaperServiceError as exc:
        return _handle_service_error(exc)
    except Exception:
        return _error_response("INTERNAL_ERROR", "Unexpected error retrying newspaper page.", 500)
