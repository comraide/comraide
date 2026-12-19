"""create user_facts table for long-term memory about the user

Revision ID: 0006_user_facts
Revises: 0005_admins
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0006_user_facts"
down_revision: str | None   = "0005_admins"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_facts",
        sa.Column("user_id", sa.BigInteger(),      nullable=False),
        sa.Column("name",    sa.String(length=64), nullable=False),
        sa.Column("value",   sa.Text(),            nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable       = False,
            server_default = sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_user_id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("user_id", "name", name="user_facts_pkey"),
    )


def downgrade() -> None:
    op.drop_table("user_facts")
