"""Tables for department tags, kept alerts, department briefs and tracked announcements. Only adds tables.

Revision ID: 013_press_insight
Revises: 012_fact_check_feed
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "013_press_insight"
down_revision: Union[str, None] = "012_fact_check_feed"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
MOMENT = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "story_departments",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("canonical_event_id", UUID, sa.ForeignKey("canonical_events.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_code", sa.String(50), nullable=False),
        sa.Column("scheme_code", sa.String(50), server_default="", nullable=False),
        sa.Column("matched_text", sa.String(200)),
        sa.Column("tagger_version", sa.String(20), nullable=False),
        sa.Column("tagged_at", MOMENT, nullable=False),
    )
    op.create_index("uq_story_departments", "story_departments", ["canonical_event_id", "department_code", "scheme_code"], unique=True)
    op.create_index("ix_story_departments_department_code", "story_departments", ["department_code"])

    op.create_table(
        "stored_alerts",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("alert_key", sa.String(100), nullable=False),
        sa.Column("rule_id", sa.String(50), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("district_code", sa.String(50)),
        sa.Column("department_code", sa.String(50)),
        sa.Column("details", postgresql.JSONB, nullable=False),
        sa.Column("first_seen_at", MOMENT, nullable=False),
        sa.Column("last_seen_at", MOMENT, nullable=False),
        sa.Column("closed_at", MOMENT),
    )
    for column in ("alert_key", "district_code", "first_seen_at"):
        op.create_index(f"ix_stored_alerts_{column}", "stored_alerts", [column])
    op.create_index("uq_stored_alerts_open", "stored_alerts", ["alert_key"], unique=True, postgresql_where=sa.text("closed_at IS NULL"))

    op.create_table(
        "alert_reads",
        sa.Column("alert_id", UUID, sa.ForeignKey("stored_alerts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("username", sa.String(100), primary_key=True),
        sa.Column("read_at", MOMENT, nullable=False),
    )

    op.create_table(
        "alert_deliveries",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("alert_id", UUID, sa.ForeignKey("stored_alerts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("recipient", sa.String(255), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("last_error", sa.Text),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("sent_at", MOMENT),
    )
    op.create_index("uq_alert_deliveries", "alert_deliveries", ["alert_id", "channel", "recipient"], unique=True)
    op.create_index("ix_alert_deliveries_status", "alert_deliveries", ["status"])

    op.create_table(
        "department_briefs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("department_code", sa.String(50), nullable=False),
        sa.Column("period", sa.String(10), nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("content", postgresql.JSONB, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("reviewed_by", sa.String(100)),
        sa.Column("reviewed_at", MOMENT),
        sa.Column("review_note", sa.Text),
    )
    op.create_index("uq_department_briefs", "department_briefs", ["department_code", "period", "start_date"], unique=True)
    op.create_index("ix_department_briefs_status", "department_briefs", ["status"])

    op.create_table(
        "tracked_announcements",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("announced_at", MOMENT, nullable=False),
        sa.Column("window_days", sa.Integer, nullable=False),
        sa.Column("department_code", sa.String(50)),
        sa.Column("district_code", sa.String(50)),
        sa.Column("source_url", sa.String(2048)),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", MOMENT, nullable=False),
        sa.Column("removed_at", MOMENT),
    )
    op.create_index("ix_tracked_announcements_announced_at", "tracked_announcements", ["announced_at"])
    op.create_index("ix_tracked_announcements_district_code", "tracked_announcements", ["district_code"])


def downgrade() -> None:
    for table in ("tracked_announcements", "department_briefs", "alert_deliveries", "alert_reads", "stored_alerts", "story_departments"):
        op.drop_table(table)
