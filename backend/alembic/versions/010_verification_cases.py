"""Store who may change verification status, and the proofs behind each change.

Revision ID: 010_verification_cases
Revises: 009_event_search_column
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "010_verification_cases"
down_revision: Union[str, None] = "009_event_search_column"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _time(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "verification_officers",
        sa.Column("username", sa.String(100), primary_key=True),
        sa.Column("granted_by", sa.String(100), nullable=False),
        _time("granted_at", nullable=False),
        sa.Column("revoked_by", sa.String(100)),
        _time("revoked_at"),
    )
    op.create_table(
        "verification_cases",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("event_id", UUID(as_uuid=True), sa.ForeignKey("canonical_events.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("decision", sa.String(50), nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("previous_verification", sa.String(50), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("opened_by", sa.String(100), nullable=False),
        _time("opened_at", nullable=False),
        sa.Column("checks", JSONB),
        sa.Column("checked_fingerprint", sa.String(64)),
        _time("checked_at"),
        sa.Column("closed_by", sa.String(100)),
        _time("closed_at"),
    )
    op.create_index("ix_verification_cases_event_id", "verification_cases", ["event_id"])
    op.create_index(
        "uq_verification_cases_open_event", "verification_cases", ["event_id"], unique=True,
        postgresql_where=sa.text("state = 'open'"),
    )
    op.create_table(
        "verification_proofs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("case_id", UUID(as_uuid=True), sa.ForeignKey("verification_cases.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(300)),
        sa.Column("issuer", sa.String(200)),
        sa.Column("reference", sa.String(200)),
        sa.Column("issued_on", sa.Date),
        sa.Column("url", sa.String(2000)),
        sa.Column("quote", sa.Text, nullable=False),
        sa.Column("text", sa.Text),
        sa.Column("content", sa.LargeBinary),
        sa.Column("mime_type", sa.String(50)),
        sa.Column("size_bytes", sa.Integer),
        sa.Column("sha256", sa.String(64)),
        sa.Column("added_by", sa.String(100), nullable=False),
        _time("added_at", nullable=False),
        _time("removed_at"),
    )
    op.create_index("ix_verification_proofs_case_id", "verification_proofs", ["case_id"])
    op.create_index("ix_verification_proofs_sha256", "verification_proofs", ["sha256"])


def downgrade() -> None:
    """Keeps the proofs: a table holding records is never dropped."""
    connection = op.get_bind()
    for table in ("verification_proofs", "verification_cases", "verification_officers"):
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")):
            raise RuntimeError(f"Downgrade refused: {table} holds verification records.")
    for table in ("verification_proofs", "verification_cases", "verification_officers"):
        op.drop_table(table)
