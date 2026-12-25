"""Mark passkeys that were registered by a signed-in user.

Registration used to need no sign-in, so existing passkeys start untrusted and stop working.
No row is deleted: their owners register again.

Revision ID: 008_passkey_trust
Revises: 007_media_event_totals
"""

from typing import Sequence, Union

from alembic import op

revision: str = "008_passkey_trust"
down_revision: Union[str, None] = "007_media_event_totals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE webauthn_credentials "
        "ADD COLUMN IF NOT EXISTS registered_signed_in BOOLEAN NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.drop_column("webauthn_credentials", "registered_signed_in")
