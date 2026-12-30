"""Merge the press insight and newspaper migration histories.

Revision ID: 014_merge_newspaper
Revises: 013_press_insight, 007_newspaper_foundation
"""

revision = "014_merge_newspaper"
down_revision = ("013_press_insight", "007_newspaper_foundation")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Both parent revisions already provide their respective schemas."""


def downgrade() -> None:
    """Return to the two parent heads without altering either schema."""
