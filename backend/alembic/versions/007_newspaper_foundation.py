"""Additive migration for Newspaper Ingestion, Storage & OCR persistence foundation.

Revision ID: 007_newspaper_foundation
Revises: 006_reconcile_ownership
Create Date: 2026-12-13 19:15:00.000000

Adds:
1. newspaper_publications
2. newspaper_editions (unique (publication_id, edition_code, publish_date))
3. newspaper_pages (unique (edition_id, page_number), lease/retry state, generic OCR metadata,
   and pg_trgm GIN index ix_newspaper_pages_ocr_text_trgm)
4. newspaper_job_outbox (dedicated operational OCR dispatch queue, strictly isolated from outbox_events)

Protected by EUREKA-DESIGN-2026-004 in-database ownership ledger and zero-drop default policy.
Preserves all existing tables and migrations 001-006 untouched.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from eureka.core.migration_ownership import (
    ensure_ledger_tables,
    get_active_claim,
    log_migration_telemetry,
    record_ownership_claim,
    revert_ownership_claim,
    verify_destruction_authorization,
)

# revision identifiers, used by Alembic (<= 32 characters)
revision: str = "007_newspaper_foundation"
down_revision: Union[str, None] = "006_reconcile_ownership"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEWSPAPER_TABLES_CREATE_ORDER = [
    "newspaper_publications",
    "newspaper_editions",
    "newspaper_pages",
    "newspaper_job_outbox",
]


def _ensure_index(inspector, table_name: str, index_name: str, columns: list[str], unique: bool = False) -> None:
    existing = {i["name"] for i in inspector.get_indexes(table_name)}
    if index_name not in existing:
        op.create_index(index_name, table_name, columns, unique=unique)


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"
    inspector = sa.inspect(bind)
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_postgres else sa.JSON()
    uuid_type = postgresql.UUID(as_uuid=True) if is_postgres else sa.String(36)

    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", revision, "UPGRADE_STARTED")

    # Verify pg_trgm availability without duplicating extension ownership from 004
    if is_postgres:
        has_trgm = bind.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm';")).scalar()
        if not has_trgm:
            op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")

    # 1. newspaper_publications
    if not inspector.has_table("newspaper_publications"):
        op.create_table(
            "newspaper_publications",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column("code", sa.String(64), nullable=False),
            sa.Column("display_name", sa.String(255), nullable=False),
            sa.Column("language", sa.String(16), nullable=False, server_default="mr"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
        op.create_index("ix_newspaper_publications_id", "newspaper_publications", ["id"])
        op.create_index("ix_newspaper_publications_code", "newspaper_publications", ["code"], unique=True)
        op.create_index("ix_newspaper_publications_is_active", "newspaper_publications", ["is_active"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_publications",
            lifecycle_status="created",
        )
    else:
        inspector = sa.inspect(bind)
        _ensure_index(inspector, "newspaper_publications", "ix_newspaper_publications_id", ["id"])
        _ensure_index(inspector, "newspaper_publications", "ix_newspaper_publications_code", ["code"], unique=True)
        _ensure_index(inspector, "newspaper_publications", "ix_newspaper_publications_is_active", ["is_active"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_publications",
            lifecycle_status="adopted",
        )

    # 2. newspaper_editions
    inspector = sa.inspect(bind)
    if not inspector.has_table("newspaper_editions"):
        op.create_table(
            "newspaper_editions",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column(
                "publication_id",
                uuid_type,
                sa.ForeignKey("newspaper_publications.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("edition_code", sa.String(64), nullable=False),
            sa.Column("publish_date", sa.Date(), nullable=False),
            sa.Column("source_type", sa.String(50), nullable=False),
            sa.Column("source_reference", sa.String(512), nullable=True),
            sa.Column("original_asset_key", sa.String(512), nullable=False),
            sa.Column("original_sha256", sa.String(64), nullable=False),
            sa.Column("expected_page_count", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(32), nullable=False, server_default="REGISTERED"),
            sa.Column("metadata_json", json_type, nullable=False, server_default="{}"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.UniqueConstraint(
                "publication_id",
                "edition_code",
                "publish_date",
                name="uq_newspaper_editions_pub_edition_date",
            ),
            sa.CheckConstraint("expected_page_count >= 1", name="ck_newspaper_editions_page_count_pos"),
        )
        op.create_index("ix_newspaper_editions_id", "newspaper_editions", ["id"])
        op.create_index("ix_newspaper_editions_publication_id", "newspaper_editions", ["publication_id"])
        op.create_index("ix_newspaper_editions_publish_date", "newspaper_editions", ["publish_date"])
        op.create_index("ix_newspaper_editions_original_sha256", "newspaper_editions", ["original_sha256"])
        op.create_index("ix_newspaper_editions_status", "newspaper_editions", ["status"])
        op.create_index("ix_newspaper_editions_pub_date", "newspaper_editions", ["publication_id", "publish_date"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_editions",
            lifecycle_status="created",
        )
    else:
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_id", ["id"])
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_publication_id", ["publication_id"])
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_publish_date", ["publish_date"])
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_original_sha256", ["original_sha256"])
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_status", ["status"])
        _ensure_index(inspector, "newspaper_editions", "ix_newspaper_editions_pub_date", ["publication_id", "publish_date"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_editions",
            lifecycle_status="adopted",
        )

    # 3. newspaper_pages
    inspector = sa.inspect(bind)
    if not inspector.has_table("newspaper_pages"):
        op.create_table(
            "newspaper_pages",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column(
                "edition_id",
                uuid_type,
                sa.ForeignKey("newspaper_editions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("page_number", sa.Integer(), nullable=False),
            sa.Column("rendered_image_key", sa.String(512), nullable=True),
            sa.Column("rendered_image_sha256", sa.String(64), nullable=True),
            sa.Column("ocr_text", sa.Text(), nullable=True),
            sa.Column("extraction_method", sa.String(32), nullable=True),
            sa.Column("ocr_engine", sa.String(64), nullable=True),
            sa.Column("ocr_model_version", sa.String(128), nullable=True),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("worker_id", sa.String(128), nullable=True),
            sa.Column("claim_token", uuid_type, nullable=True),
            sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.UniqueConstraint("edition_id", "page_number", name="uq_newspaper_pages_edition_page"),
            sa.CheckConstraint("page_number >= 1", name="ck_newspaper_pages_page_num_pos"),
            sa.CheckConstraint("attempt_count >= 0", name="ck_newspaper_pages_attempt_nonneg"),
        )
        op.create_index("ix_newspaper_pages_id", "newspaper_pages", ["id"])
        op.create_index("ix_newspaper_pages_edition_id", "newspaper_pages", ["edition_id"])
        op.create_index("ix_newspaper_pages_status", "newspaper_pages", ["status"])
        op.create_index("ix_newspaper_pages_status_lease", "newspaper_pages", ["status", "lease_expires_at"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_pages",
            lifecycle_status="created",
        )
    else:
        _ensure_index(inspector, "newspaper_pages", "ix_newspaper_pages_id", ["id"])
        _ensure_index(inspector, "newspaper_pages", "ix_newspaper_pages_edition_id", ["edition_id"])
        _ensure_index(inspector, "newspaper_pages", "ix_newspaper_pages_status", ["status"])
        _ensure_index(inspector, "newspaper_pages", "ix_newspaper_pages_status_lease", ["status", "lease_expires_at"])
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_pages",
            lifecycle_status="adopted",
        )

    # PostgreSQL pg_trgm GIN index for typo-tolerant OCR text lookup
    if is_postgres:
        inspector = sa.inspect(bind)
        page_indexes = {i["name"] for i in inspector.get_indexes("newspaper_pages")}
        trgm_idx = "ix_newspaper_pages_ocr_text_trgm"
        if trgm_idx not in page_indexes:
            op.execute(f"CREATE INDEX IF NOT EXISTS {trgm_idx} ON newspaper_pages USING gin (ocr_text gin_trgm_ops);")
            record_ownership_claim(
                bind,
                revision=revision,
                revision_order=700,
                object_type="index",
                parent_object="newspaper_pages",
                object_name=trgm_idx,
                lifecycle_status="created",
            )
        else:
            record_ownership_claim(
                bind,
                revision=revision,
                revision_order=700,
                object_type="index",
                parent_object="newspaper_pages",
                object_name=trgm_idx,
                lifecycle_status="adopted",
            )

    # 4. newspaper_job_outbox (dedicated operational outbox)
    inspector = sa.inspect(bind)
    if not inspector.has_table("newspaper_job_outbox"):
        op.create_table(
            "newspaper_job_outbox",
            sa.Column("id", uuid_type, primary_key=True),
            sa.Column(
                "edition_id",
                uuid_type,
                sa.ForeignKey("newspaper_editions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "page_id",
                uuid_type,
                sa.ForeignKey("newspaper_pages.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("job_type", sa.String(64), nullable=False, server_default="PAGE_OCR"),
            sa.Column("payload", json_type, nullable=False, server_default="{}"),
            sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("celery_task_id", sa.String(128), nullable=True),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.CheckConstraint("attempts >= 0", name="ck_newspaper_job_outbox_attempts_nonneg"),
        )
        op.create_index("ix_newspaper_job_outbox_id", "newspaper_job_outbox", ["id"])
        op.create_index("ix_newspaper_job_outbox_edition_id", "newspaper_job_outbox", ["edition_id"])
        op.create_index("ix_newspaper_job_outbox_page_id", "newspaper_job_outbox", ["page_id"])
        op.create_index("ix_newspaper_job_outbox_status", "newspaper_job_outbox", ["status"])
        op.create_index(
            "ix_newspaper_job_outbox_dispatch_poll",
            "newspaper_job_outbox",
            ["status", "available_at", "created_at"],
        )
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_job_outbox",
            lifecycle_status="created",
        )
    else:
        _ensure_index(inspector, "newspaper_job_outbox", "ix_newspaper_job_outbox_id", ["id"])
        _ensure_index(inspector, "newspaper_job_outbox", "ix_newspaper_job_outbox_edition_id", ["edition_id"])
        _ensure_index(inspector, "newspaper_job_outbox", "ix_newspaper_job_outbox_page_id", ["page_id"])
        _ensure_index(inspector, "newspaper_job_outbox", "ix_newspaper_job_outbox_status", ["status"])
        _ensure_index(
            inspector,
            "newspaper_job_outbox",
            "ix_newspaper_job_outbox_dispatch_poll",
            ["status", "available_at", "created_at"],
        )
        record_ownership_claim(
            bind,
            revision=revision,
            revision_order=700,
            object_type="table",
            object_name="newspaper_job_outbox",
            lifecycle_status="adopted",
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"
    inspector = sa.inspect(bind)

    ensure_ledger_tables(bind)
    log_migration_telemetry("MIGRATION_START", revision, "DOWNGRADE_STARTED")

    if is_postgres:
        trgm_idx = "ix_newspaper_pages_ocr_text_trgm"
        claim = get_active_claim(bind, "index", trgm_idx, parent_object="newspaper_pages")
        status = claim["lifecycle_status"] if claim else "unknown"
        if status == "created":
            op.execute(f"DROP INDEX IF EXISTS {trgm_idx};")
            revert_ownership_claim(bind, revision, "index", trgm_idx, "DOWNGRADE_DROP", parent_object="newspaper_pages")
        else:
            revert_ownership_claim(bind, revision, "index", trgm_idx, "DOWNGRADE_PRESERVE", parent_object="newspaper_pages")

    for tbl in reversed(NEWSPAPER_TABLES_CREATE_ORDER):
        if not inspector.has_table(tbl):
            continue
        claim = get_active_claim(bind, "table", tbl)
        status = claim["lifecycle_status"] if claim else "unknown"
        if status == "created":
            if verify_destruction_authorization(bind, down_revision or "006_reconcile_ownership", f"public.table..{tbl}"):
                op.drop_table(tbl)
                revert_ownership_claim(bind, revision, "table", tbl, "DOWNGRADE_DROP")
            else:
                revert_ownership_claim(bind, revision, "table", tbl, "DOWNGRADE_PRESERVE")
        else:
            revert_ownership_claim(bind, revision, "table", tbl, "DOWNGRADE_PRESERVE")
