"""Source-neutral newspaper acquisition adapters (completely isolated from BaseIngestionAdapter)."""

from __future__ import annotations

import abc
from datetime import date
from typing import Any, Dict, Optional

from eureka.newspaper.contracts import EditionBundle, PageInventoryItem, resolve_publication_code
from eureka.newspaper.storage import compute_sha256_bytes
from eureka.newspaper.validators import (
    DEFAULT_MAX_PAGES_PER_EDITION,
    DEFAULT_MAX_UPLOAD_BYTES,
    DEFAULT_MAX_ZIP_COMPRESSION_RATIO,
    DEFAULT_MAX_ZIP_ENTRIES,
    DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES,
    PDFPageCounter,
    PackageValidationError,
    inspect_and_validate_pdf_bytes,
    sanitize_upload_filename,
    validate_zip_package,
)


class BaseNewspaperAdapter(abc.ABC):
    """Abstract adapter normalizing authorized newspaper deliveries into EditionBundle.

    Intentionally separate from `eureka.quad_ingestion.base.BaseIngestionAdapter` (which expects
    single-event `RawEvent` payloads) and contains zero OCR logic.
    """

    adapter_name: str = "base_newspaper"
    source_type: str = "unknown"

    @abc.abstractmethod
    def acquire(self, **kwargs: Any) -> EditionBundle:
        """Acquire, validate, and normalize one source delivery into an EditionBundle."""


class DirectUploadAdapter(BaseNewspaperAdapter):
    """Normalizes authorized direct PDF or ZIP newspaper uploads into EditionBundle."""

    adapter_name = "direct_upload"
    source_type = "direct_upload"

    def __init__(
        self,
        *,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        max_pages: int = DEFAULT_MAX_PAGES_PER_EDITION,
        max_zip_entries: int = DEFAULT_MAX_ZIP_ENTRIES,
        max_zip_uncompressed_bytes: int = DEFAULT_MAX_ZIP_UNCOMPRESSED_BYTES,
        max_zip_compression_ratio: float = DEFAULT_MAX_ZIP_COMPRESSION_RATIO,
        custom_pdf_page_counter: Optional[PDFPageCounter] = None,
    ) -> None:
        self.max_upload_bytes = max_upload_bytes
        self.max_pages = max_pages
        self.max_zip_entries = max_zip_entries
        self.max_zip_uncompressed_bytes = max_zip_uncompressed_bytes
        self.max_zip_compression_ratio = max_zip_compression_ratio
        self.custom_pdf_page_counter = custom_pdf_page_counter

    def acquire(
        self,
        *,
        publication_code: str,
        publication_name: str,
        edition_code: str,
        publish_date: date,
        filename: str,
        payload: bytes,
        source_reference: Optional[str] = None,
        expected_sha256: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> EditionBundle:
        """Validate uploaded PDF or ZIP bytes and return a normalized EditionBundle."""
        safe_filename, ext = sanitize_upload_filename(filename)

        if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
            raise PackageValidationError("Uploaded package payload cannot be empty.")
        raw = bytes(payload)
        actual_sha = compute_sha256_bytes(raw)
        if expected_sha256 is not None and actual_sha != expected_sha256.strip().lower():
            raise PackageValidationError(
                f"Uploaded package SHA-256 mismatch: expected {expected_sha256}, got {actual_sha}."
            )

        canonical_pub = resolve_publication_code(publication_code, strict=False)
        meta = dict(metadata or {})
        meta["adapter_name"] = self.adapter_name
        meta["original_filename"] = safe_filename
        if (publication_code or "").strip().lower() != canonical_pub:
            meta["input_publication_alias"] = (publication_code or "").strip().lower()

        if ext == ".pdf":
            pdf_summary = inspect_and_validate_pdf_bytes(
                raw,
                max_bytes=self.max_upload_bytes,
                max_pages=self.max_pages,
                custom_page_counter=self.custom_pdf_page_counter,
            )
            meta["pdf_version"] = pdf_summary.pdf_version
            inventory = tuple(
                PageInventoryItem(
                    page_number=pno,
                    filename=safe_filename,
                    extension=".pdf",
                    size_bytes=pdf_summary.size_bytes,
                    sha256=pdf_summary.sha256,
                    payload=None,
                )
                for pno in range(1, pdf_summary.page_count + 1)
            )
            expected_pages = pdf_summary.page_count
        else:
            zip_summary = validate_zip_package(
                raw,
                max_zip_bytes=self.max_upload_bytes,
                max_entries=self.max_zip_entries,
                max_uncompressed_bytes=self.max_zip_uncompressed_bytes,
                max_compression_ratio=self.max_zip_compression_ratio,
                max_pages=self.max_pages,
                custom_pdf_page_counter=self.custom_pdf_page_counter,
            )
            meta["zip_entry_count"] = zip_summary.entry_count
            meta["zip_uncompressed_bytes"] = zip_summary.total_uncompressed_bytes
            inventory = zip_summary.entries
            expected_pages = len(inventory)

        return EditionBundle(
            publication_code=publication_code.strip().lower(),
            publication_name=publication_name.strip(),
            edition_code=edition_code.strip().lower(),
            publish_date=publish_date,
            source_type=self.source_type,
            source_reference=source_reference or safe_filename,
            original_filename=safe_filename,
            original_extension=ext,
            original_payload=raw,
            original_sha256=actual_sha,
            expected_page_count=expected_pages,
            page_inventory=inventory,
            metadata=meta,
        )
