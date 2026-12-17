"""Add users and associate transcript messages with them.

Revision ID: 0002_users
Revises: 0001_messages
Create Date: 2026-12-17 00:00:00 UTC
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str                        = "0002_users"
down_revision: str | None                 = "0001_messages"
branch_labels: str | Sequence[str] | None = None
depends_on:    str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("telegram_user_id", name="users_pkey"),
    )
    op.add_column("messages", sa.Column("user_id", sa.BigInteger(), nullable=True))
    op.execute(
        """\
        INSERT INTO users (telegram_user_id)
        SELECT DISTINCT chat_id
        FROM messages
        """
    )
    op.execute("UPDATE messages SET user_id = chat_id")
    op.alter_column("messages", "user_id", nullable=False)
    op.create_foreign_key(
        "messages_user_id_fkey",
        "messages",
        "users",
        ["user_id"],
        ["telegram_user_id"],
        ondelete="RESTRICT",
    )
    op.drop_index("messages_ready_type_date_idx", table_name="messages")
    op.create_index(
        "messages_ready_type_date_idx",
        "messages",
        ["user_id", "event_type", "event_date"],
        unique           = False,
        postgresql_where = sa.text("status = 'ready' AND direction = 'inbound'"),
    )


def downgrade() -> None:
    op.drop_index("messages_ready_type_date_idx", table_name="messages")
    op.create_index(
        "messages_ready_type_date_idx",
        "messages",
        ["chat_id", "event_type", "event_date"],
        unique           = False,
        postgresql_where = sa.text("status = 'ready' AND direction = 'inbound'"),
    )
    op.drop_constraint("messages_user_id_fkey", "messages", type_="foreignkey")
    op.drop_column("messages", "user_id")
    op.drop_table("users")
