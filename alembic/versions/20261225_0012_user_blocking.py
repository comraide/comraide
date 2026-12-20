"""user blocking marker for operator moderation

Operators can block abusive users from the admin interface. The block is a
nullable timestamp on the user row: set means blocked since that instant,
NULL means not blocked. A blocked user's incoming messages are neither
stored nor processed on any channel. The timestamp shape rather than a
boolean keeps the audit information of when the decision was made and makes
unblocking a simple reset to NULL.

Revision ID: 0012_user_blocking
Revises: 0011_web_messages
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0012_user_blocking"
down_revision: str | None   = "0011_web_messages"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "blocked_at")
