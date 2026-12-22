"""rich-content metadata on outbound messages

Outbound system messages can carry structured presentation metadata - the
dynamic values of the rich template they were rendered from (for reminder
notifications, the content line). The metadata is the source of truth for
rich rendering in the user interface and for future re-rendering of the
telegram widget state when the underlying extraction is reprocessed. NULL on
rows without rich presentation - every inbound row and plain outbound ones.

Revision ID: 0013_message_meta
Revises: 0012_user_blocking
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision:      str          = "0013_message_meta"
down_revision: str | None   = "0012_user_blocking"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("meta", JSONB, nullable=True))
    op.create_check_constraint(
        "messages_meta_object_check",
        "messages",
        "meta IS NULL OR jsonb_typeof(meta) = 'object'",
    )


def downgrade() -> None:
    op.drop_constraint("messages_meta_object_check", "messages", type_="check")
    op.drop_column("messages", "meta")
