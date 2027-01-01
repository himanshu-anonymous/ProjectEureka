"""Reusable, authorized backend service layer backing future Newspaper API routes (Phase 4D.3).

Wraps existing repositories, acquisition service, private storage, and retry helpers without
registering any FastAPI routes in `eureka.api.main`. Enforces:
- Feature-flag gating (`NEWSPAPER_PIPELINE_ENABLED`)
- RBAC + district scope checks via `authorization.py`
- Cross-edition page verification
- Strict exclusion of internal keys, filesystem paths, worker IDs, claim tokens, and evidence JSON
- Non-admin denial of `include_mock=True`
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, selectinload

from eureka.core.config import Settings, get_settings
from eureka.newspaper.adapters import DirectUploadAdapter
from eureka.newspaper.contracts import ContractValidationError, resolve_publication_code
from eureka.newspaper.api_contracts import (
    NewspaperOperationsDTO,
    NewspaperEditionDetailDTO,
    NewspaperEditionSummaryDTO,
    NewspaperPageImagePayloadDTO,
    NewspaperPageMetadataDTO,
    NewspaperPageRetryResponseDTO,
    NewspaperPageTextDTO,
    NewspaperProcessingStatusDTO,
    NewspaperPublicationDTO,
    NewspaperSearchHitDTO,
    NewspaperSearchRequestDTO,
    NewspaperSearchResponseDTO,
    NewspaperUploadAcceptedDTO,
    NewspaperUploadRequestDTO,
)
from eureka.newspaper.authorization import (
    NewspaperAuthError,
    NewspaperAuthorizationError,
    NewspaperOperation,
    authorize_edition_access,
    authorize_operation,
    authorize_page_access,
    build_district_scope_filter_codes,
    can_include_mock,
    is_edition_in_principal_scope,
    resolve_canonical_district_code,
    sanitize_error_detail,
)
from eureka.newspaper.enums import NewspaperPageStatus
from eureka.newspaper.models import NewspaperEdition, NewspaperPage, NewspaperPublication
from eureka.newspaper.processing import rerun_failed_page
from eureka.newspaper.rendering import (
    PREVIEW_DEFAULT_CONTENT_TYPE,
    get_page_preview_key_if_present,
    is_valid_webp_preview_bytes,
    parse_image_dimensions,
)
from eureka.newspaper.repositories import (
    NewspaperPipelineDisabledError,
    get_edition_with_pages,
    is_mock_page_extraction,
    list_active_publications,
    normalize_newspaper_query,
    require_newspaper_pipeline_enabled,
    search_newspaper_pages,
)
from eureka.newspaper.services import DuplicateEditionConflictError, NewspaperAcquisitionService
from eureka.newspaper.storage import (
    AssetNotFoundError,
    InvalidAssetKeyError,
    LocalNewspaperStorage,
    NewspaperStorageError,
    StorageIntegrityError,
)
from eureka.newspaper.validators import PDFPageCounter, PackageValidationError

DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100
IST_TZ = ZoneInfo("Asia/Kolkata")
_IMAGE_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
}


class NewspaperServiceError(RuntimeError):
    """Structured error carrying stable error code and proposed HTTP status mapping."""

    def __init__(self, message: str, *, error_code: str, http_status: int) -> None:
        super().__init__(sanitize_error_detail(message))
        self.error_code = error_code
        self.http_status = http_status


def _extract_optional_pagination_meta(
    edition: NewspaperEdition,
    physical_page_number: int,
) -> Tuple[Optional[str], Optional[str], Optional[bool]]:
    """Read optional pagination metadata only if explicitly present; never fabricate values."""
    meta = edition.metadata_json if isinstance(edition.metadata_json, Mapping) else {}
    supplement = meta.get("supplement_label")
    supplement_label = str(supplement).strip() if isinstance(supplement, str) and supplement.strip() else None

    printed_num: Optional[str] = None
    is_spread: Optional[bool] = None
    page_meta_map = meta.get("page_metadata")
    if isinstance(page_meta_map, Mapping):
        entry = page_meta_map.get(str(physical_page_number))
        if isinstance(entry, Mapping):
            raw_printed = entry.get("printed_page_number")
            if isinstance(raw_printed, str) and raw_printed.strip():
                printed_num = raw_printed.strip()
            raw_spread = entry.get("is_double_page_spread")
            if isinstance(raw_spread, bool):
                is_spread = raw_spread
            raw_sup = entry.get("supplement_label")
            if isinstance(raw_sup, str) and raw_sup.strip():
                supplement_label = raw_sup.strip()

    return printed_num, supplement_label, is_spread


def _read_header_prefix(storage: LocalNewspaperStorage, asset_key: str, max_bytes: int = 65536) -> bytes:
    """Read only the leading image header bytes (never loads full broadsheet into memory)."""
    path = storage.resolve_path(asset_key)
    with open(path, "rb") as handle:
        return handle.read(max_bytes)


def _build_page_metadata_dto(
    edition: NewspaperEdition,
    page: NewspaperPage,
    *,
    storage: Optional[LocalNewspaperStorage] = None,
) -> NewspaperPageMetadataDTO:
    printed_num, supplement_label, is_spread = _extract_optional_pagination_meta(edition, page.page_number)
    safe_err = sanitize_error_detail(page.last_error) if page.last_error else None
    is_mock = is_mock_page_extraction(page.extraction_method, page.ocr_engine)
    preview_key = (
        get_page_preview_key_if_present(storage, page.rendered_image_key, page.rendered_image_sha256)
        if storage is not None
        else None
    )
    return NewspaperPageMetadataDTO(
        page_id=page.id,
        edition_id=page.edition_id,
        physical_page_number=page.page_number,
        printed_page_number=printed_num,
        supplement_label=supplement_label,
        is_double_page_spread=is_spread,
        status=page.status,
        image_available=bool(page.rendered_image_key),
        image_sha256=page.rendered_image_sha256,
        preview_available=preview_key is not None,
        preview_content_type=PREVIEW_DEFAULT_CONTENT_TYPE if preview_key is not None else None,
        ocr_text_available=bool(page.ocr_text and page.ocr_text.strip()),
        extraction_method=page.extraction_method,
        ocr_engine=page.ocr_engine,
        ocr_model_version=page.ocr_model_version,
        is_mock=is_mock,
        engine_confidence_score=page.confidence,
        accuracy_verified=False,
        attempt_count=page.attempt_count,
        error_summary=safe_err,
    )


def _summarize_edition(edition: NewspaperEdition, publication: NewspaperPublication) -> NewspaperEditionSummaryDTO:
    pages = list(edition.pages or [])
    completed = sum(1 for p in pages if p.status == NewspaperPageStatus.COMPLETED.value)
    failed = sum(1 for p in pages if p.status == NewspaperPageStatus.FAILED.value)
    in_flight = len(pages) - completed - failed
    meta = edition.metadata_json if isinstance(edition.metadata_json, Mapping) else {}
    reg = meta.get("regional_variant")
    sup = meta.get("supplement_label")
    return NewspaperEditionSummaryDTO(
        edition_id=edition.id,
        publication_code=publication.code,
        publication_name=publication.display_name,
        edition_code=edition.edition_code,
        publish_date=edition.publish_date,
        source_type=edition.source_type,
        status=edition.status,
        expected_page_count=edition.expected_page_count,
        regional_variant=str(reg).strip() if isinstance(reg, str) and reg.strip() else None,
        supplement_label=str(sup).strip() if isinstance(sup, str) and sup.strip() else None,
        completed_pages=completed,
        failed_pages=failed,
        pending_or_processing_pages=in_flight,
        updated_at=edition.updated_at,
    )


class NewspaperReadService:
    """Authorized, sanitized backend service interface for future Newspaper HTTP routes."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def _require_enabled(self) -> Settings:
        try:
            return require_newspaper_pipeline_enabled(self.settings)
        except NewspaperPipelineDisabledError as exc:
            raise NewspaperServiceError(str(exc), error_code="FEATURE_DISABLED", http_status=503) from exc

    def _auth_op(self, principal: Any, op: NewspaperOperation):
        try:
            return authorize_operation(principal, op)
        except NewspaperAuthError as exc:
            status_code = 401 if exc.error_code == "UNAUTHORIZED" else 403
            raise NewspaperServiceError(str(exc), error_code=exc.error_code, http_status=status_code) from exc

    def _load_authorized_edition(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        op: NewspaperOperation,
    ) -> NewspaperEdition:
        edition = get_edition_with_pages(session, edition_id)
        if edition is None:
            raise NewspaperServiceError("Edition not found.", error_code="NOT_FOUND", http_status=404)
        try:
            authorize_edition_access(principal, op, edition)
        except NewspaperAuthError as exc:
            status_code = 401 if exc.error_code == "UNAUTHORIZED" else 403
            raise NewspaperServiceError(str(exc), error_code=exc.error_code, http_status=status_code) from exc
        return edition

    def _load_authorized_page(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        page_id: uuid.UUID,
        op: NewspaperOperation,
    ) -> Tuple[NewspaperEdition, NewspaperPage]:
        edition = self._load_authorized_edition(session, principal, edition_id, op)
        page = session.get(NewspaperPage, page_id)
        if page is None:
            raise NewspaperServiceError("Page not found.", error_code="NOT_FOUND", http_status=404)
        try:
            authorize_page_access(principal, op, edition, page)
        except NewspaperAuthError as exc:
            status_code = 401 if exc.error_code == "UNAUTHORIZED" else 403
            raise NewspaperServiceError(str(exc), error_code=exc.error_code, http_status=status_code) from exc
        return edition, page

    def operations(self, session: Session, principal: Any) -> NewspaperOperationsDTO:
        self._require_enabled()
        actor = self._auth_op(principal, NewspaperOperation.LIST_PUBLICATIONS)
        if not actor.is_state_admin:
            return NewspaperOperationsDTO(can_manage=False)
        self._auth_op(principal, NewspaperOperation.ADMIN_INGESTION)
        receipts = dict(session.execute(
            select(NewspaperEdition.source_type, func.max(NewspaperEdition.created_at))
            .group_by(NewspaperEdition.source_type)
        ).all())
        return NewspaperOperationsDTO(
            can_manage=True, sftp_enabled=self.settings.NEWSPAPER_SFTP_ENABLED,
            last_sftp_receipt=receipts.get("sftp_pull"), last_upload=receipts.get("direct_upload"),
        )

    def list_publications(self, session: Session, principal: Any) -> List[NewspaperPublicationDTO]:
        self._require_enabled()
        self._auth_op(principal, NewspaperOperation.LIST_PUBLICATIONS)
        pubs = list_active_publications(session)
        return [
            NewspaperPublicationDTO(
                code=p.code,
                display_name=p.display_name,
                language=p.language,
                is_active=p.is_active,
            )
            for p in pubs
        ]

    def list_editions(
        self,
        session: Session,
        principal: Any,
        *,
        publication_code: Optional[str] = None,
        edition_code: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        limit: int = DEFAULT_LIST_LIMIT,
        offset: int = 0,
    ) -> List[NewspaperEditionSummaryDTO]:
        self._require_enabled()
        actor = self._auth_op(principal, NewspaperOperation.LIST_EDITIONS)
        if date_from is not None and date_to is not None and date_from > date_to:
            raise NewspaperServiceError("date_from must be <= date_to.", error_code="VALIDATION_ERROR", http_status=400)
        try:
            district_scope = build_district_scope_filter_codes(actor)
        except NewspaperAuthError as exc:
            raise NewspaperServiceError(str(exc), error_code=exc.error_code, http_status=403) from exc

        bounded_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        bounded_offset = max(0, int(offset))

        stmt = (
            select(NewspaperEdition)
            .join(NewspaperPublication, NewspaperEdition.publication_id == NewspaperPublication.id)
            .options(selectinload(NewspaperEdition.pages), selectinload(NewspaperEdition.publication))
        )
        if publication_code and publication_code.strip():
            canon_pub = resolve_publication_code(publication_code, strict=False)
            stmt = stmt.where(NewspaperPublication.code == canon_pub)
        if edition_code and edition_code.strip():
            stmt = stmt.where(NewspaperEdition.edition_code == edition_code.strip().lower())
        if date_from is not None:
            stmt = stmt.where(NewspaperEdition.publish_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(NewspaperEdition.publish_date <= date_to)
        stmt = stmt.order_by(
            NewspaperEdition.publish_date.desc(),
            NewspaperPublication.code.asc(),
            NewspaperEdition.edition_code.asc(),
            NewspaperEdition.id.asc(),
        )
        # Apply district-scope filtering consistently before bounding results.
        if district_scope is None:
            rows = list(session.execute(stmt.limit(bounded_limit).offset(bounded_offset)).scalars().all())
        else:
            candidates = list(session.execute(stmt).scalars().all())
            scoped = [
                ed
                for ed in candidates
                if is_edition_in_principal_scope(actor, edition_code=ed.edition_code, metadata_json=ed.metadata_json)
            ]
            rows = scoped[bounded_offset : bounded_offset + bounded_limit]

        return [_summarize_edition(ed, ed.publication) for ed in rows]

    def get_edition_detail(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        *,
        storage: Optional[LocalNewspaperStorage] = None,
    ) -> NewspaperEditionDetailDTO:
        self._require_enabled()
        edition = self._load_authorized_edition(session, principal, edition_id, NewspaperOperation.VIEW_PAGE)
        pages = sorted(edition.pages, key=lambda p: p.page_number)
        return NewspaperEditionDetailDTO(
            edition=_summarize_edition(edition, edition.publication),
            pages=[_build_page_metadata_dto(edition, p, storage=storage) for p in pages],
        )

    def list_edition_pages(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        *,
        limit: int = MAX_LIST_LIMIT,
        offset: int = 0,
        storage: Optional[LocalNewspaperStorage] = None,
    ) -> List[NewspaperPageMetadataDTO]:
        self._require_enabled()
        edition = self._load_authorized_edition(session, principal, edition_id, NewspaperOperation.VIEW_PAGE)
        bounded_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        bounded_offset = max(0, int(offset))
        ordered = sorted(edition.pages, key=lambda p: p.page_number)
        return [
            _build_page_metadata_dto(edition, p, storage=storage)
            for p in ordered[bounded_offset : bounded_offset + bounded_limit]
        ]

    def get_page_metadata(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        page_id: uuid.UUID,
        *,
        storage: Optional[LocalNewspaperStorage] = None,
    ) -> NewspaperPageMetadataDTO:
        self._require_enabled()
        edition, page = self._load_authorized_page(
            session, principal, edition_id, page_id, NewspaperOperation.VIEW_PAGE
        )
        return _build_page_metadata_dto(edition, page, storage=storage)

    def get_page_image(
        self,
        session: Session,
        storage: LocalNewspaperStorage,
        principal: Any,
        edition_id: uuid.UUID,
        page_id: uuid.UUID,
        *,
        variant: str = "original",
    ) -> NewspaperPageImagePayloadDTO:
        self._require_enabled()
        norm_variant = (variant or "original").strip().lower()
        if norm_variant not in ("original", "preview"):
            raise NewspaperServiceError(
                f"Invalid image variant {variant!r}; expected 'original' or 'preview'.",
                error_code="VALIDATION_ERROR",
                http_status=400,
            )

        _edition, page = self._load_authorized_page(
            session, principal, edition_id, page_id, NewspaperOperation.ACCESS_PAGE_IMAGE
        )
        if not page.rendered_image_key:
            raise NewspaperServiceError(
                "Rendered page image is not yet available.",
                error_code="ASSET_UNAVAILABLE",
                http_status=404,
            )

        orig_sha = (page.rendered_image_sha256 or "").strip().lower()
        orig_ext = Path(page.rendered_image_key).suffix.lower()
        preview_key = get_page_preview_key_if_present(storage, page.rendered_image_key, orig_sha)
        preview_available = preview_key is not None

        if norm_variant == "preview":
            if preview_key is None:
                raise NewspaperServiceError(
                    "Preview image is not available for this page.",
                    error_code="PREVIEW_UNAVAILABLE",
                    http_status=404,
                )
            try:
                raw = storage.read_bytes(preview_key)
                if not is_valid_webp_preview_bytes(raw, verify_decode=False):
                    raise NewspaperServiceError(
                        "Preview image failed integrity verification.",
                        error_code="PREVIEW_CORRUPT",
                        http_status=422,
                    )
            except AssetNotFoundError as exc:
                raise NewspaperServiceError(
                    "Preview image asset is missing.",
                    error_code="PREVIEW_UNAVAILABLE",
                    http_status=404,
                ) from exc
            except (InvalidAssetKeyError, NewspaperStorageError) as exc:
                raise NewspaperServiceError(
                    "Preview image could not be retrieved safely.",
                    error_code="STORAGE_ERROR",
                    http_status=500,
                ) from exc

            from eureka.newspaper.storage import compute_sha256_bytes

            preview_sha = compute_sha256_bytes(raw)
            img_w, img_h = parse_image_dimensions(raw, ".webp")
            orig_w: Optional[int] = None
            orig_h: Optional[int] = None
            if orig_ext in (".png", ".jpg", ".jpeg", ".webp"):
                try:
                    header_bytes = _read_header_prefix(storage, page.rendered_image_key)
                    orig_w, orig_h = parse_image_dimensions(header_bytes, orig_ext)
                except Exception:
                    orig_w, orig_h = None, None
            return NewspaperPageImagePayloadDTO(
                page_id=page.id,
                edition_id=page.edition_id,
                physical_page_number=page.page_number,
                content_type=PREVIEW_DEFAULT_CONTENT_TYPE,
                sha256=preview_sha,
                size_bytes=len(raw),
                image_width_px=img_w,
                image_height_px=img_h,
                representation="preview",
                original_sha256=orig_sha,
                original_width_px=orig_w,
                original_height_px=orig_h,
                preview_available=True,
                content=raw,
            )

        try:
            raw = storage.read_bytes(
                page.rendered_image_key,
                expected_sha256=page.rendered_image_sha256,
            )
        except AssetNotFoundError as exc:
            raise NewspaperServiceError(
                "Rendered page image asset is missing.",
                error_code="ASSET_UNAVAILABLE",
                http_status=404,
            ) from exc
        except StorageIntegrityError as exc:
            raise NewspaperServiceError(
                "Rendered page image failed integrity verification.",
                error_code="STORAGE_INTEGRITY_ERROR",
                http_status=500,
            ) from exc
        except (InvalidAssetKeyError, NewspaperStorageError) as exc:
            raise NewspaperServiceError(
                "Rendered page image could not be retrieved safely.",
                error_code="STORAGE_ERROR",
                http_status=500,
            ) from exc

        img_w, img_h = parse_image_dimensions(raw, orig_ext)
        return NewspaperPageImagePayloadDTO(
            page_id=page.id,
            edition_id=page.edition_id,
            physical_page_number=page.page_number,
            content_type=_IMAGE_MIME_BY_EXT.get(orig_ext, "application/octet-stream"),
            sha256=orig_sha,
            size_bytes=len(raw),
            image_width_px=img_w,
            image_height_px=img_h,
            representation="original",
            original_sha256=orig_sha,
            original_width_px=img_w,
            original_height_px=img_h,
            preview_available=preview_available,
            content=raw,
        )

    def get_page_text(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        page_id: uuid.UUID,
        *,
        include_mock: bool = False,
    ) -> NewspaperPageTextDTO:
        self._require_enabled()
        edition, page = self._load_authorized_page(
            session, principal, edition_id, page_id, NewspaperOperation.READ_OCR_TEXT
        )
        if include_mock and not can_include_mock(principal):
            raise NewspaperServiceError(
                "include_mock requires administrative authorization.",
                error_code="FORBIDDEN",
                http_status=403,
            )
        is_mock = is_mock_page_extraction(page.extraction_method, page.ocr_engine)
        text_visible = bool(
            page.status == NewspaperPageStatus.COMPLETED.value
            and page.ocr_text
            and page.ocr_text.strip()
            and (not is_mock or include_mock)
        )
        printed_num, _, _ = _extract_optional_pagination_meta(edition, page.page_number)
        return NewspaperPageTextDTO(
            page_id=page.id,
            edition_id=edition.id,
            publication_code=edition.publication.code,
            edition_code=edition.edition_code,
            publish_date=edition.publish_date,
            physical_page_number=page.page_number,
            printed_page_number=printed_num,
            status=page.status,
            image_available=bool(page.rendered_image_key),
            ocr_text_available=text_visible,
            ocr_text=page.ocr_text if text_visible else None,
            extraction_method=page.extraction_method if text_visible else None,
            ocr_engine=page.ocr_engine if text_visible else None,
            ocr_model_version=page.ocr_model_version if text_visible else None,
            is_mock=is_mock if text_visible else False,
            engine_confidence_score=page.confidence if text_visible else None,
            accuracy_verified=False,
            error_summary=sanitize_error_detail(page.last_error) if page.last_error else None,
        )

    def search_content(
        self,
        session: Session,
        principal: Any,
        req: NewspaperSearchRequestDTO,
    ) -> NewspaperSearchResponseDTO:
        cfg = self._require_enabled()
        actor = self._auth_op(principal, NewspaperOperation.SEARCH_CONTENT)
        if req.include_mock and not can_include_mock(actor):
            raise NewspaperServiceError(
                "include_mock requires administrative authorization.",
                error_code="FORBIDDEN",
                http_status=403,
            )
        try:
            district_scope = build_district_scope_filter_codes(actor)
        except NewspaperAuthError as exc:
            raise NewspaperServiceError(str(exc), error_code=exc.error_code, http_status=403) from exc

        if req.date_from is not None and req.date_to is not None and req.date_from > req.date_to:
            raise NewspaperServiceError("date_from must be <= date_to.", error_code="VALIDATION_ERROR", http_status=400)

        # Normalize explicit publication_code alias (unknown slugs return empty/error safely).
        canon_pub: Optional[str] = None
        if req.publication_code and req.publication_code.strip():
            try:
                canon_pub = resolve_publication_code(req.publication_code, strict=False)
            except ContractValidationError as exc:
                raise NewspaperServiceError(str(exc), error_code="VALIDATION_ERROR", http_status=400) from exc

        # If searching a specific edition_id, verify existence and authorization explicitly.
        if req.edition_id is not None:
            self._load_authorized_edition(session, actor, req.edition_id, NewspaperOperation.SEARCH_CONTENT)

        # Archive date-window guardrails using IST (Asia/Kolkata) calendar dates.
        # Specific edition_id or explicit publish_date bypasses the archive default so historical lookups work.
        default_days = max(1, int(getattr(cfg, "NEWSPAPER_SEARCH_DEFAULT_ARCHIVE_DAYS", 7)))
        max_days = max(default_days, int(getattr(cfg, "NEWSPAPER_SEARCH_MAX_ARCHIVE_DAYS", 30)))
        timeout_ms = int(getattr(cfg, "NEWSPAPER_SEARCH_TIMEOUT_MS", 5000))

        eff_date_from = req.date_from
        eff_date_to = req.date_to
        if req.edition_id is None and req.publish_date is None:
            today_ist = datetime.now(IST_TZ).date()
            if eff_date_from is None and eff_date_to is None:
                eff_date_to = today_ist
                eff_date_from = today_ist - timedelta(days=default_days - 1)
            elif eff_date_from is not None and eff_date_to is None:
                eff_date_to = min(today_ist, eff_date_from + timedelta(days=max_days - 1))
                if eff_date_to < eff_date_from:
                    eff_date_to = eff_date_from
            elif eff_date_from is None and eff_date_to is not None:
                eff_date_from = eff_date_to - timedelta(days=max_days - 1)
            if eff_date_from is not None and eff_date_to is not None:
                span_days = (eff_date_to - eff_date_from).days + 1
                if span_days > max_days:
                    raise NewspaperServiceError(
                        f"Archive search range ({span_days} days) exceeds max single-request window ({max_days} days).",
                        error_code="VALIDATION_ERROR",
                        http_status=400,
                    )

        # Resolve authorized edition IDs in DB BEFORE LIMIT/OFFSET so district-scoped search never
        # silently drops eligible hits behind higher-ranked out-of-scope editions.
        allowed_edition_ids: Optional[List[uuid.UUID]] = None
        if district_scope is not None:
            ed_rows = session.execute(
                select(NewspaperEdition.id, NewspaperEdition.edition_code, NewspaperEdition.metadata_json)
            ).all()
            allowed_edition_ids = [
                row[0]
                for row in ed_rows
                if is_edition_in_principal_scope(actor, edition_code=row[1], metadata_json=row[2] or {})
            ]

        probe_limit = min(200, req.limit + 1)
        try:
            raw_hits = search_newspaper_pages(
                session,
                query=req.query,
                publication_code=canon_pub,
                edition_code=req.edition_code,
                edition_id=req.edition_id,
                publish_date=req.publish_date,
                date_from=eff_date_from,
                date_to=eff_date_to,
                page_number=req.physical_page_number,
                fuzzy=req.fuzzy,
                include_mock=req.include_mock,
                allowed_edition_ids=allowed_edition_ids,
                limit=probe_limit,
                offset=req.offset,
                statement_timeout_ms=timeout_ms,
            )
        except OperationalError as exc:
            session.rollback()
            orig_code = getattr(getattr(exc, "orig", None), "pgcode", None)
            if orig_code == "57014" or "statement timeout" in str(exc).lower():
                raise NewspaperServiceError(
                    "Search timed out; narrow your date range or disable fuzzy matching.",
                    error_code="SEARCH_TIMEOUT",
                    http_status=503,
                ) from exc
            raise NewspaperServiceError(
                "Newspaper search temporarily unavailable.",
                error_code="SEARCH_UNAVAILABLE",
                http_status=503,
            ) from exc

        has_more = len(raw_hits) > req.limit
        selected = raw_hits[: req.limit]
        fuzzy_applied = any(h.match_mode == "trigram_fuzzy" for h in selected)

        dto_hits = [
            NewspaperSearchHitDTO(
                publication_code=h.publication_code,
                publication_name=h.publication_name,
                edition_id=h.edition_id,
                edition_code=h.edition_code,
                publish_date=h.publish_date,
                page_id=h.page_id,
                physical_page_number=h.page_number,
                extraction_method=h.extraction_method,
                ocr_engine=h.ocr_engine,
                ocr_model_version=h.ocr_model_version,
                is_mock=h.is_mock,
                engine_confidence_score=h.confidence,
                accuracy_verified=False,
                snippet=h.snippet,
                match_mode=h.match_mode,
                similarity_score=h.similarity_score,
                image_available=bool(h.rendered_image_key),
            )
            for h in selected
        ]
        return NewspaperSearchResponseDTO(
            query_normalized=normalize_newspaper_query(req.query),
            count=len(dto_hits),
            limit=req.limit,
            offset=req.offset,
            has_more=has_more,
            fuzzy_applied=fuzzy_applied,
            effective_date_from=req.publish_date if req.publish_date is not None else eff_date_from,
            effective_date_to=req.publish_date if req.publish_date is not None else eff_date_to,
            hits=dto_hits,
        )

    def get_processing_status(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
    ) -> NewspaperProcessingStatusDTO:
        self._require_enabled()
        edition = self._load_authorized_edition(
            session, principal, edition_id, NewspaperOperation.VIEW_PROCESSING_STATUS
        )
        pages = list(edition.pages or [])
        completed = sum(1 for p in pages if p.status == NewspaperPageStatus.COMPLETED.value)
        failed = sum(1 for p in pages if p.status == NewspaperPageStatus.FAILED.value)
        retry_elig = sum(1 for p in pages if p.status == NewspaperPageStatus.RETRY_ELIGIBLE.value)
        processing = sum(1 for p in pages if p.status == NewspaperPageStatus.PROCESSING.value)
        pending_q = sum(
            1 for p in pages if p.status in (NewspaperPageStatus.PENDING.value, NewspaperPageStatus.QUEUED.value,
                                             NewspaperPageStatus.REMOTE_PENDING.value)
        )
        images_ready = sum(1 for p in pages if p.rendered_image_key)
        mock_pages = sum(1 for p in pages if is_mock_page_extraction(p.extraction_method, p.ocr_engine))
        return NewspaperProcessingStatusDTO(
            edition_id=edition.id,
            publication_code=edition.publication.code,
            edition_code=edition.edition_code,
            publish_date=edition.publish_date,
            edition_status=edition.status,
            expected_page_count=edition.expected_page_count,
            completed_pages=completed,
            failed_pages=failed,
            retry_eligible_pages=retry_elig,
            processing_pages=processing,
            pending_or_queued_pages=pending_q,
            images_ready_pages=images_ready,
            mock_pages=mock_pages,
        )

    def upload_edition(
        self,
        session: Session,
        storage: LocalNewspaperStorage,
        principal: Any,
        req: NewspaperUploadRequestDTO,
        *,
        custom_pdf_page_counter: Optional[PDFPageCounter] = None,
        strict_publication_code: bool = False,
    ) -> NewspaperUploadAcceptedDTO:
        self._require_enabled()
        self._auth_op(principal, NewspaperOperation.UPLOAD_EDITION)
        try:
            canon_pub = resolve_publication_code(req.publication_code, strict=strict_publication_code)
        except ContractValidationError as exc:
            raise NewspaperServiceError(str(exc), error_code="VALIDATION_ERROR", http_status=400) from exc

        # Derive canonical district metadata strictly server-side from validated edition_code;
        # callers cannot inject arbitrary authorization metadata through upload APIs.
        trusted_meta: Dict[str, Any] = {}
        canon_district = resolve_canonical_district_code(req.edition_code)
        if canon_district is not None:
            trusted_meta["district_code"] = canon_district

        adapter = DirectUploadAdapter(custom_pdf_page_counter=custom_pdf_page_counter)
        try:
            bundle = adapter.acquire(
                publication_code=canon_pub,
                publication_name=req.publication_name,
                edition_code=req.edition_code,
                publish_date=req.publish_date,
                filename=req.filename,
                payload=req.payload,
                source_reference=req.source_reference,
                metadata=trusted_meta or None,
            )
            outcome = NewspaperAcquisitionService(settings=self.settings).register_bundle(
                session, storage, bundle, process_after=req.process_after
            )
        except DuplicateEditionConflictError as exc:
            raise NewspaperServiceError(str(exc), error_code="CONFLICT", http_status=409) from exc
        except (PackageValidationError, ValueError) as exc:
            raise NewspaperServiceError(str(exc), error_code="VALIDATION_ERROR", http_status=400) from exc
        except NewspaperStorageError as exc:
            raise NewspaperServiceError(str(exc), error_code="STORAGE_ERROR", http_status=500) from exc

        return NewspaperUploadAcceptedDTO(
            edition_id=outcome.edition_id,
            publication_code=bundle.publication_code,
            edition_code=bundle.edition_code,
            publish_date=req.publish_date,
            status=outcome.status,
            original_sha256=outcome.original_sha256,
            page_count=outcome.page_count,
            jobs_enqueued=outcome.outbox_jobs_created,
            created=outcome.created,
            deduplicated=outcome.deduplicated,
        )

    def retry_failed_page(
        self,
        session: Session,
        principal: Any,
        edition_id: uuid.UUID,
        page_id: uuid.UUID,
    ) -> NewspaperPageRetryResponseDTO:
        self._require_enabled()
        edition, page = self._load_authorized_page(
            session, principal, edition_id, page_id, NewspaperOperation.RETRY_FAILED_PAGE
        )
        if page.status not in (
            NewspaperPageStatus.FAILED.value,
            NewspaperPageStatus.RETRY_ELIGIBLE.value,
        ):
            raise NewspaperServiceError(
                f"Page in status '{page.status}' is not eligible for retry.",
                error_code="PAGE_NOT_RETRYABLE",
                http_status=409,
            )
        try:
            rerun_failed_page(session, page_id=page.id, settings=self.settings)
        except NewspaperPipelineDisabledError as exc:
            raise NewspaperServiceError(str(exc), error_code="FEATURE_DISABLED", http_status=503) from exc
        except ValueError as exc:
            raise NewspaperServiceError(str(exc), error_code="PAGE_NOT_RETRYABLE", http_status=409) from exc

        session.refresh(page)
        session.refresh(edition)
        return NewspaperPageRetryResponseDTO(
            edition_id=edition.id,
            page_id=page.id,
            physical_page_number=page.page_number,
            page_status=page.status,
            edition_status=edition.status,
            requeued=True,
        )


def count_public_records(session: Session) -> Dict[str, int]:
    """Lightweight diagnostic counts (used by internal admin/test verification only)."""
    return {
        "publications": int(session.execute(select(func.count(NewspaperPublication.id))).scalar_one()),
        "editions": int(session.execute(select(func.count(NewspaperEdition.id))).scalar_one()),
        "pages": int(session.execute(select(func.count(NewspaperPage.id))).scalar_one()),
    }
