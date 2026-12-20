"""channel-neutral message keys, reply linkage and web identifier allocation

Web-originated messaging makes the transcript truly channel-generic: the
telegram-centric ``telegram_message_id`` column becomes ``external_id``, the
channel-local message key for any channel type. Outbound rows gain a nullable
``in_reply_to_id`` link to the inbound message they answer, so deleting a
user message can remove the system's answers with it; the link cascades, so
answers never outlive their source. Web channels have no external authority
allocating message identifiers the way Telegram does, so a single PostgreSQL
sequence mints channel-local keys for web rows.

Revision ID: 0011_web_messages
Revises: 0010_channels
Create Date: 2026-12-24

"""

from collections.abc import Sequence

from alembic import op

revision:      str          = "0011_web_messages"
down_revision: str | None   = "0010_channels"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE messages RENAME COLUMN telegram_message_id TO external_id")
    op.execute(
        """ALTER TABLE messages ADD COLUMN in_reply_to_id BIGINT
        REFERENCES messages(id) ON DELETE CASCADE"""
    )
    op.execute("CREATE SEQUENCE web_external_id_seq")


def downgrade() -> None:
    op.execute("DROP SEQUENCE web_external_id_seq")
    op.execute("ALTER TABLE messages DROP COLUMN in_reply_to_id")
    op.execute("ALTER TABLE messages RENAME COLUMN external_id TO telegram_message_id")
