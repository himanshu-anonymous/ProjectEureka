"""Engine-neutral Phase 3 acquisition & registration service with deduplication and orphan cleanup."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.newspaper.contracts import EditionBundle
from eureka.newspaper.repositories import (
    get_edition_by_logical_key,
    get_publication_by_code,
    persist_edition_bundle_with_assets,
    require_newspaper_pipeline_enabled,
)
from eureka.newspaper.storage import LocalNewspaperStorage


class DuplicateEditionConflictError(RuntimeError):
    """Raised when the same (publication, edition_code, publish_date) arrives with a different SHA-256."""


@dataclass(frozen=True)
class AcquisitionOutcome:
    """Result returned by NewspaperAcquisitionService after ingesting one EditionBundle."""

    edition_id: uuid.UUID
    publication_id: uuid.UUID
    status: str
    original_asset_key: str
    original_sha256: str
    page_count: int
    outbox_jobs_created: int
    created: bool
    deduplicated: bool


class NewspaperAcquisitionService:
    """Coordinates idempotent deduplication, private storage persistence, and DB registration."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def register_bundle(
        self,
        session: Session,
        storage: LocalNewspaperStorage,
        bundle: EditionBundle,
        *,
        process_after: Optional[datetime] = None,
    ) -> AcquisitionOutcome:
        """Persist one validated EditionBundle idempotently inside the caller's session/transaction.

        Never invokes OCR inference, QUAD ingestion, IRF binding, or Neo4j outbox_events.
        """
        require_newspaper_pipeline_enabled(self.settings)

        # 1. Deduplication check against logical uniqueness (publication_id, edition_code, publish_date)
        existing_pub = get_publication_by_code(session, bundle.publication_code)
        if existing_pub is not None:
            existing_ed = get_edition_by_logical_key(
                session,
                publication_id=existing_pub.id,
                edition_code=bundle.edition_code,
                publish_date=bundle.publish_date,
            )
            if existing_ed is not None:
                if existing_ed.original_sha256 == bundle.original_sha256:
                    return AcquisitionOutcome(
                        edition_id=existing_ed.id,
                        publication_id=existing_pub.id,
                        status=existing_ed.status,
                        original_asset_key=existing_ed.original_asset_key,
                        original_sha256=existing_ed.original_sha256,
                        page_count=len(existing_ed.pages) or existing_ed.expected_page_count,
                        outbox_jobs_created=0,
                        created=False,
                        deduplicated=True,
                    )
                raise DuplicateEditionConflictError(
                    f"Edition conflict for ({bundle.publication_code}, {bundle.edition_code}, "
                    f"{bundle.publish_date}): existing SHA-256={existing_ed.original_sha256} "
                    f"differs from incoming SHA-256={bundle.original_sha256}."
                )

        # 2. Extract pre-packaged raster images if ZIP delivered PNG/JPEG/TIFF pages directly
        page_images: List[Tuple[int, bytes]] = [
            (item.page_number, item.payload)
            for item in bundle.page_inventory
            if item.payload is not None and item.extension in (".png", ".jpg", ".jpeg", ".tiff")
        ]

        # 3. Persist assets + publication/edition/pages + dedicated newspaper_job_outbox atomically
        edition, pages, jobs = persist_edition_bundle_with_assets(
            session,
            storage,
            publication_code=bundle.publication_code,
            publication_name=bundle.publication_name,
            edition_code=bundle.edition_code,
            publish_date=bundle.publish_date,
            source_type=bundle.source_type,
            original_payload=bundle.original_payload,
            original_extension=bundle.original_extension,
            page_images=page_images or None,
            expected_page_count=bundle.expected_page_count,
            source_reference=bundle.source_reference,
            process_after=process_after,
            metadata_json={**bundle.metadata, "page_inventory": [
                {
                    "page_number": item.page_number,
                    "filename": item.filename,
                    "extension": item.extension,
                    "size_bytes": item.size_bytes,
                    "sha256": item.sha256,
                }
                for item in bundle.page_inventory
            ]},
        )

        return AcquisitionOutcome(
            edition_id=edition.id,
            publication_id=edition.publication_id,
            status=edition.status,
            original_asset_key=edition.original_asset_key,
            original_sha256=edition.original_sha256,
            page_count=len(pages),
            outbox_jobs_created=len(jobs),
            created=True,
            deduplicated=False,
        )
