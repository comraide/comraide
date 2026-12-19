"""users gain the Telegram username and display name when available

Revision ID: 0009_user_identity
Revises: 0008_reminders
Create Date: 2026-12-22

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0009_user_identity"
down_revision: str | None   = "0008_reminders"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("username",   sa.String(length=32), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("first_name", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("last_name",  sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "last_name")
    op.drop_column("users", "first_name")
    op.drop_column("users", "username")
