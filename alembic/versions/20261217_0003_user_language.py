"""Store the latest raw Telegram interface language code for each user.

Revision ID: 0003_user_language
Revises: 0002_users
Create Date: 2026-12-17 00:00:00 UTC
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str                        = "0003_user_language"
down_revision: str | None                 = "0002_users"
branch_labels: str | Sequence[str] | None = None
depends_on:    str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("language_code", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "language_code")
