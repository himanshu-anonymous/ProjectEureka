"""Store the sample of headlines an officer tags by hand to measure accuracy.

Revision ID: 011_headline_checks
Revises: 010_verification_cases
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "011_headline_checks"
down_revision: Union[str, None] = "010_verification_cases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "headline_checks",
        sa.Column("event_id", UUID(as_uuid=True), sa.ForeignKey("canonical_events.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("position", sa.Integer, nullable=False, unique=True),
        sa.Column("program_district", sa.String(10)),
        sa.Column("program_tone", sa.String(10), nullable=False),
        sa.Column("drawn_by", sa.String(100), nullable=False),
        sa.Column("drawn_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("district", sa.String(10)),
        sa.Column("tone", sa.String(10)),
        sa.Column("checked_by", sa.String(100)),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table("headline_checks")
