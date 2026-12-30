"""Add per-district media_events totals.

Creates an empty table and the trigger function only. It does not read media_events and does not
attach the triggers: scripts/backfill_media_totals.py does both in one transaction, so the totals
are either complete or empty. Readers fall back to a live aggregate while the table is empty.

Revision ID: 007_media_event_totals
Revises: 006_reconcile_ownership
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "007_media_event_totals"
down_revision: Union[str, None] = "006_reconcile_ownership"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPLY_FUNCTION = """
CREATE OR REPLACE FUNCTION apply_media_event_totals() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'TRUNCATE' THEN
        UPDATE media_event_totals
        SET records = 0, fast = 0, resolved = 0, sentiment_sum = 0, sentiment_rows = 0;
        RETURN NULL;
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM 1 FROM media_event_totals ORDER BY district, event_type FOR UPDATE;
        UPDATE media_event_totals t
        SET records = t.records - d.records, fast = t.fast - d.fast, resolved = t.resolved - d.resolved,
            sentiment_sum = t.sentiment_sum - d.sentiment_sum, sentiment_rows = t.sentiment_rows - d.sentiment_rows
        FROM (
            SELECT coalesce(district, '') AS district, coalesce(event_type, '') AS event_type, count(*) AS records,
                   count(*) FILTER (WHERE turnaround_time_mins <= 60) AS fast,
                   count(*) FILTER (WHERE crisis_resolved) AS resolved,
                   coalesce(sum(sentiment_score), 0) AS sentiment_sum, count(sentiment_score) AS sentiment_rows
            FROM old_rows GROUP BY 1, 2
        ) d
        WHERE t.district = d.district AND t.event_type = d.event_type;
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        INSERT INTO media_event_totals AS t
            (district, event_type, records, fast, resolved, sentiment_sum, sentiment_rows)
        SELECT coalesce(district, ''), coalesce(event_type, ''), count(*),
               count(*) FILTER (WHERE turnaround_time_mins <= 60),
               count(*) FILTER (WHERE crisis_resolved),
               coalesce(sum(sentiment_score), 0), count(sentiment_score)
        FROM new_rows GROUP BY 1, 2 ORDER BY 1, 2
        ON CONFLICT (district, event_type) DO UPDATE
        SET records = t.records + excluded.records, fast = t.fast + excluded.fast,
            resolved = t.resolved + excluded.resolved,
            sentiment_sum = t.sentiment_sum + excluded.sentiment_sum,
            sentiment_rows = t.sentiment_rows + excluded.sentiment_rows;
    END IF;
    RETURN NULL;
END $$
"""


def upgrade() -> None:
    op.create_table(
        "media_event_totals",
        sa.Column("district", sa.String(100), primary_key=True),
        sa.Column("event_type", sa.String(100), primary_key=True),
        sa.Column("records", sa.BigInteger(), nullable=False),
        sa.Column("fast", sa.BigInteger(), nullable=False),
        sa.Column("resolved", sa.BigInteger(), nullable=False),
        sa.Column("sentiment_sum", sa.Float(), nullable=False),
        sa.Column("sentiment_rows", sa.BigInteger(), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(APPLY_FUNCTION)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS apply_media_event_totals() CASCADE")
    op.drop_table("media_event_totals")
