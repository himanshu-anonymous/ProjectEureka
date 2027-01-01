"""SQLAlchemy 2.0 ORM models for the Newspaper Ingestion & OCR subsystem.

Reuses Project EUREKA's shared Declarative Base, UUIDPrimaryKeyMixin, and TimestampMixin.
Keeps OCR engine, model, and extraction metadata strictly generic (no engine hardcoded).
"""

import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from eureka.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from eureka.newspaper.enums import (
    NewspaperEditionStatus,
    NewspaperOutboxStatus,
    NewspaperPageStatus,
)


class NewspaperPublication(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Canonical registry of authorized newspaper titles (e.g., loksatta, lokmat, sakal)."""

    __tablename__ = "newspaper_publications"

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="mr")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    editions: Mapped[List["NewspaperEdition"]] = relationship(
        "NewspaperEdition",
        back_populates="publication",
    )


class NewspaperEdition(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One regional edition bundle for a publication on a specific publication date."""

    __tablename__ = "newspaper_editions"
    __table_args__ = (
        UniqueConstraint(
            "publication_id",
            "edition_code",
            "publish_date",
            name="uq_newspaper_editions_pub_edition_date",
        ),
        CheckConstraint("expected_page_count >= 1", name="ck_newspaper_editions_page_count_pos"),
        Index("ix_newspaper_editions_pub_date", "publication_id", "publish_date"),
    )

    publication_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("newspaper_publications.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    edition_code: Mapped[str] = mapped_column(String(64), nullable=False)
    publish_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    source_reference: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    original_asset_key: Mapped[str] = mapped_column(String(512), nullable=False)
    original_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expected_page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=NewspaperEditionStatus.REGISTERED.value,
        index=True,
    )
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    publication: Mapped["NewspaperPublication"] = relationship(
        "NewspaperPublication",
        back_populates="editions",
    )
    pages: Mapped[List["NewspaperPage"]] = relationship(
        "NewspaperPage",
        back_populates="edition",
        cascade="all, delete-orphan",
        order_by="NewspaperPage.page_number",
    )
    outbox_jobs: Mapped[List["NewspaperJobOutbox"]] = relationship(
        "NewspaperJobOutbox",
        back_populates="edition",
        cascade="all, delete-orphan",
    )


class NewspaperPage(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-page asset keys, generic OCR provenance, extracted text, and lease state."""

    __tablename__ = "newspaper_pages"
    __table_args__ = (
        UniqueConstraint("edition_id", "page_number", name="uq_newspaper_pages_edition_page"),
        CheckConstraint("page_number >= 1", name="ck_newspaper_pages_page_num_pos"),
        CheckConstraint("attempt_count >= 0", name="ck_newspaper_pages_attempt_nonneg"),
        Index("ix_newspaper_pages_status_lease", "status", "lease_expires_at"),
    )

    edition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("newspaper_editions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    rendered_image_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    rendered_image_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ocr_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    ocr_engine: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    ocr_model_version: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=NewspaperPageStatus.PENDING.value,
        index=True,
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    worker_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    claim_token: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    edition: Mapped["NewspaperEdition"] = relationship(
        "NewspaperEdition",
        back_populates="pages",
    )
    outbox_jobs: Mapped[List["NewspaperJobOutbox"]] = relationship(
        "NewspaperJobOutbox",
        back_populates="page",
        cascade="all, delete-orphan",
    )


class NewspaperJobOutbox(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Dedicated operational outbox for Newspaper OCR dispatch (strictly isolated from outbox_events)."""

    __tablename__ = "newspaper_job_outbox"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_newspaper_job_outbox_attempts_nonneg"),
        Index(
            "ix_newspaper_job_outbox_dispatch_poll",
            "status",
            "available_at",
            "created_at",
        ),
    )

    edition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("newspaper_editions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("newspaper_pages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_type: Mapped[str] = mapped_column(String(64), nullable=False, default="PAGE_OCR")
    payload: Mapped[Dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=NewspaperOutboxStatus.PENDING.value,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    celery_task_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    edition: Mapped["NewspaperEdition"] = relationship(
        "NewspaperEdition",
        back_populates="outbox_jobs",
    )
    page: Mapped["NewspaperPage"] = relationship(
        "NewspaperPage",
        back_populates="outbox_jobs",
    )
