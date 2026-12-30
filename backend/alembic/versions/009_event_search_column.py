"""Add a stored, indexed search column to canonical_events.

Copilot search used to parse the text of every approved event for each question.

Revision ID: 009_event_search_column
Revises: 008_passkey_trust
"""

from typing import Sequence, Union

from alembic import op

revision: str = "009_event_search_column"
down_revision: Union[str, None] = "008_passkey_trust"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Same spelling rules as fold() in eureka.copilot.hybrid_retriever, fixed here because rows store the result.
FOLD_FROM = "०१२३४५६७८९\u0929\u0931\u0934\u0958\u0959\u095a\u095b\u095c\u095d\u095e\u095f\u200c\u200d\u093c"
FOLD_TO = "0123456789\u0928\u0930\u0933\u0915\u0916\u0917\u091c\u0921\u0922\u092b\u092f"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE canonical_events ADD COLUMN IF NOT EXISTS search_tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, translate(
            coalesce(title, '') || ' ' || coalesce(summary, '') || ' ' ||
            coalesce(district_name, '') || ' ' || coalesce(department_name, ''),
            '{FOLD_FROM}', '{FOLD_TO}'
        ))) STORED
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_canonical_events_search_tsv ON canonical_events USING gin (search_tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_canonical_events_search_tsv")
    op.execute("ALTER TABLE canonical_events DROP COLUMN IF EXISTS search_tsv")
