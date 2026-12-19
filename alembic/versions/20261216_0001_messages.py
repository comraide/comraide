"""Create the single messages table.

Revision ID: 0001_messages
Revises:
Create Date: 2026-12-16 00:00:00 UTC
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision:      str                        = "0001_messages"
down_revision: str | None                 = None
branch_labels: str | Sequence[str] | None = None
depends_on:    str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "messages",
        sa.Column("chat_id",             sa.BigInteger(),            nullable=False),
        sa.Column("telegram_message_id", sa.BigInteger(),            nullable=False),
        sa.Column("direction",           sa.String(length=16),       nullable=False),
        sa.Column("body",                sa.Text(),                  nullable=False),
        sa.Column("sent_at",             sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_changed_at",   sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_update_id",      sa.BigInteger(),            nullable=True),
        sa.Column("timezone",            sa.String(length=64),       nullable=False),
        sa.Column("event_date",          sa.Date(),                  nullable=True),
        sa.Column("status",              sa.String(length=16),       nullable=False),
        sa.Column("event_type",          sa.Text(),                  nullable=True),
        sa.Column(
            "data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default = sa.text("'{}'::jsonb"),
            nullable       = False,
        ),
        sa.Column("generation", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint(
            "direction IN ('inbound', 'outbound')",
            name="messages_direction_check",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'ready', 'ignored', 'failed')",
            name="messages_status_check",
        ),
        sa.CheckConstraint("jsonb_typeof(data) = 'object'", name="messages_data_object_check"),
        sa.CheckConstraint(
            """\
            (status = 'ready' AND direction = 'inbound'
            AND event_type IS NOT NULL AND event_date IS NOT NULL)
            OR (status <> 'ready' AND event_type IS NULL AND event_date IS NULL)
            """.strip(),
            name="messages_ready_fields_check",
        ),
        sa.PrimaryKeyConstraint("chat_id", "telegram_message_id", name="messages_pkey"),
    )
    op.create_index(
        "messages_ready_type_date_idx",
        "messages",
        ["chat_id", "event_type", "event_date"],
        unique           = False,
        postgresql_where = sa.text("status = 'ready' AND direction = 'inbound'"),
    )


def downgrade() -> None:
    op.drop_index(
        "messages_ready_type_date_idx",
        table_name       = "messages",
        postgresql_where = sa.text("status = 'ready' AND direction = 'inbound'"),
    )
    op.drop_table("messages")
