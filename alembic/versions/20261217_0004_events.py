"""Move interpretation into a hierarchical events table and drop legacy derived columns.

This is a clean-slate development migration approved by the project owner: all existing
messages rows are deleted before the legacy derived columns are dropped. The events table
starts empty and is filled only by newly processed messages.

Revision ID: 0004_events
Revises: 0003_user_language
Create Date: 2026-12-17 00:00:00 UTC
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision:      str                        = "0004_events"
down_revision: str | None                 = "0003_user_language"
branch_labels: str | Sequence[str] | None = None
depends_on:    str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM messages"))
    op.drop_index("messages_ready_type_date_idx", table_name="messages")
    op.drop_constraint("messages_ready_fields_check", "messages", type_="check")
    op.drop_constraint("messages_data_object_check", "messages", type_="check")
    op.drop_column("messages", "event_type")
    op.drop_column("messages", "event_date")
    op.drop_column("messages", "data")

    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("chat_id",             sa.BigInteger(),             nullable=False),
        sa.Column("telegram_message_id", sa.BigInteger(),             nullable=False),
        sa.Column("parent_id",           sa.BigInteger(),             nullable=True),
        sa.Column("tags",                postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("event_date",          sa.Date(),                   nullable=False),
        sa.Column(
            "data",
            postgresql.JSONB(),
            nullable       = False,
            server_default = sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(
            ["chat_id", "telegram_message_id"],
            ["messages.chat_id", "messages.telegram_message_id"],
            ondelete = "CASCADE",
        ),
        sa.ForeignKeyConstraint(["parent_id"], ["events.id"], ondelete="CASCADE"),
        sa.CheckConstraint("cardinality(tags) >= 1", name="events_tags_nonempty_check"),
        sa.CheckConstraint("jsonb_typeof(data) = 'object'", name="events_data_object_check"),
    )
    op.create_index("events_message_idx", "events", ["chat_id", "telegram_message_id"])
    op.create_index("events_parent_idx",  "events", ["parent_id"])
    op.create_index("events_date_idx",    "events", ["event_date"])


def downgrade() -> None:
    op.drop_table("events")
    op.add_column(
        "messages",
        sa.Column(
            "data",
            postgresql.JSONB(),
            nullable       = False,
            server_default = sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column("messages", sa.Column("event_date", sa.Date(), nullable=True))
    op.add_column("messages", sa.Column("event_type", sa.Text(), nullable=True))
    op.create_check_constraint(
        "messages_data_object_check", "messages", "jsonb_typeof(data) = 'object'"
    )
    ready_sql = """
(status = 'ready' AND direction = 'inbound'
AND event_type IS NOT NULL AND event_date IS NOT NULL)
OR (status <> 'ready' AND event_type IS NULL AND event_date IS NULL)
""".strip()
    op.create_check_constraint("messages_ready_fields_check", "messages", ready_sql)
    op.create_index(
        "messages_ready_type_date_idx",
        "messages",
        ["user_id", "event_type", "event_date"],
        postgresql_where = sa.text("status = 'ready' AND direction = 'inbound'"),
    )
