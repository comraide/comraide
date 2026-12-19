"""create admins table for the web admin interface

Revision ID: 0005_admins
Revises: 0004_events
Create Date: 2026-12-17

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0005_admins"
down_revision: str | None   = "0004_events"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admins",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("email",         sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable       = False,
            server_default = sa.text("now()"),
        ),
        sa.UniqueConstraint("email", name="admins_email_key"),
    )


def downgrade() -> None:
    op.drop_table("admins")
