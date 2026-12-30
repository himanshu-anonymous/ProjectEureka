"""Mark sample rumour tickets and let a score be saved without a rumour part.

Revision ID: 012_fact_check_feed
Revises: 011_headline_checks
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "012_fact_check_feed"
down_revision: Union[str, None] = "011_headline_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("fact_check_tickets", sa.Column("origin", sa.String(20)))
    op.alter_column("pillar_score_snapshots", "volume_score", existing_type=sa.Float, nullable=True)
    # Until now only the two seed scripts created tickets, always for a "Collector Desk". Nobody has acted on these.
    op.execute(
        """
        UPDATE fact_check_tickets t SET origin = 'demo'
        WHERE t.assigned_to LIKE 'Collector Desk %'
          AND NOT EXISTS (SELECT 1 FROM human_review_actions a WHERE a.entity_id = t.id)
        """
    )


def downgrade() -> None:
    # Refuses while partial scores exist: writing a number into them would invent a result.
    op.alter_column("pillar_score_snapshots", "volume_score", existing_type=sa.Float, nullable=False)
    op.drop_column("fact_check_tickets", "origin")
