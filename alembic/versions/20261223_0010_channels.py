"""messages move under per-user channels with surrogate message keys

The transcript model generalizes from one implicit Telegram conversation per
user to explicit channels: a user owns many channels (telegram, web) and a
channel owns many messages. Users keep their Telegram numeric id as the
primary key because Telegram login is the only sign-in mechanism. Messages
gain a surrogate identity primary key; events and reminders reference it
instead of the composite Telegram addressing. The channel implies the user,
so the denormalized messages.user_id and chat_id columns are dropped. All
existing rows are preserved: every user gains one telegram channel keyed by
their user id and every transcript row is re-linked in place.

Revision ID: 0010_channels
Revises: 0009_user_identity
Create Date: 2026-12-23

"""

import textwrap
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0010_channels"
down_revision: str | None   = "0009_user_identity"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE users RENAME COLUMN telegram_user_id TO id")

    op.create_table(
        "channels",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("user_id",     sa.BigInteger(),          nullable=False),
        sa.Column("type",        sa.String(length=16),     nullable=False),
        sa.Column("external_id", sa.BigInteger(),          nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable       = False,
            server_default = sa.text("now()"),
        ),
        sa.CheckConstraint("type IN ('telegram', 'web')", name="channels_type_check"),
        sa.UniqueConstraint("type", "external_id", name="channels_type_external_key"),
        sa.UniqueConstraint("user_id", "type", name="channels_user_type_key"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="channels_user_id_fkey",
            ondelete="RESTRICT",
        ),
    )
    op.execute(
        textwrap.dedent(
            """\
            INSERT INTO channels (user_id, type, external_id)
             SELECT id, 'telegram', id FROM users
            """
        )
    )

    op.execute("ALTER TABLE messages ADD COLUMN id BIGINT GENERATED ALWAYS AS IDENTITY")
    op.execute("ALTER TABLE messages ADD COLUMN channel_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE messages m SET channel_id = c.id FROM channels c
             WHERE c.type = 'telegram' AND c.user_id = m.user_id
            """
        )
    )
    op.execute("ALTER TABLE messages ALTER COLUMN channel_id SET NOT NULL")
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE messages ADD CONSTRAINT messages_channel_id_fkey
             FOREIGN KEY (channel_id) REFERENCES channels(id) ON DELETE RESTRICT
            """
        )
    )
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE messages ADD CONSTRAINT messages_channel_message_key
             UNIQUE (channel_id, telegram_message_id)
            """
        )
    )

    # The key swap happens before the dependent re-keying: the composite
    # foreign keys are dropped first, the surrogate primary key replaces the
    # composite one, and events/reminders then reference the real primary key.
    op.execute("ALTER TABLE events DROP CONSTRAINT events_chat_id_telegram_message_id_fkey")
    op.execute("ALTER TABLE reminders DROP CONSTRAINT reminders_chat_id_telegram_message_id_fkey")
    op.execute("ALTER TABLE messages DROP CONSTRAINT messages_pkey")
    op.execute("ALTER TABLE messages ADD PRIMARY KEY (id)")

    op.execute("ALTER TABLE events ADD COLUMN message_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE events e SET message_id = m.id FROM messages m
             WHERE m.chat_id = e.chat_id AND m.telegram_message_id = e.telegram_message_id
            """
        )
    )
    op.execute("ALTER TABLE events ALTER COLUMN message_id SET NOT NULL")
    op.execute("DROP INDEX events_message_idx")
    op.execute("DROP INDEX events_open_idx")
    op.execute("ALTER TABLE events DROP COLUMN chat_id")
    op.execute("ALTER TABLE events DROP COLUMN telegram_message_id")
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE events ADD CONSTRAINT events_message_id_fkey
             FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
            """
        )
    )
    op.execute("CREATE INDEX events_message_idx ON events (message_id)")
    op.execute(
        textwrap.dedent(
            """\
            CREATE INDEX events_open_idx ON events (message_id)
             WHERE finished_at IS NULL AND started_at IS NOT NULL
            """
        )
    )

    op.execute("ALTER TABLE reminders ADD COLUMN message_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE reminders r SET message_id = m.id FROM messages m
             WHERE m.chat_id = r.chat_id AND m.telegram_message_id = r.telegram_message_id
            """
        )
    )
    op.execute("ALTER TABLE reminders ALTER COLUMN message_id SET NOT NULL")
    op.execute("ALTER TABLE reminders DROP COLUMN chat_id")
    op.execute("ALTER TABLE reminders DROP COLUMN telegram_message_id")
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE reminders ADD CONSTRAINT reminders_message_id_fkey
             FOREIGN KEY (message_id) REFERENCES messages(id) ON DELETE CASCADE
            """
        )
    )

    op.execute("ALTER TABLE messages DROP CONSTRAINT messages_user_id_fkey")
    op.execute("ALTER TABLE messages DROP COLUMN user_id")
    op.execute("ALTER TABLE messages DROP COLUMN chat_id")


def downgrade() -> None:
    # Mirror image of the upgrade: first restore the Telegram addressing columns
    # on messages and events/reminders as plain data, then swap the key
    # structures in the only order the dependencies allow.
    op.execute("ALTER TABLE messages ADD COLUMN chat_id BIGINT")
    op.execute("ALTER TABLE messages ADD COLUMN user_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE messages m SET chat_id = c.external_id, user_id = c.user_id
             FROM channels c WHERE c.id = m.channel_id
            """
        )
    )
    op.execute("ALTER TABLE messages ALTER COLUMN chat_id SET NOT NULL")
    op.execute("ALTER TABLE messages ALTER COLUMN user_id SET NOT NULL")
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE messages ADD CONSTRAINT messages_user_id_fkey
             FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
            """
        )
    )

    op.execute("ALTER TABLE events ADD COLUMN chat_id BIGINT")
    op.execute("ALTER TABLE events ADD COLUMN telegram_message_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE events e SET chat_id = m.chat_id, telegram_message_id = m.telegram_message_id
             FROM messages m WHERE m.id = e.message_id
            """
        )
    )
    op.execute("ALTER TABLE events ALTER COLUMN chat_id SET NOT NULL")
    op.execute("ALTER TABLE events ALTER COLUMN telegram_message_id SET NOT NULL")

    op.execute("ALTER TABLE reminders ADD COLUMN chat_id BIGINT")
    op.execute("ALTER TABLE reminders ADD COLUMN telegram_message_id BIGINT")
    op.execute(
        textwrap.dedent(
            """\
            UPDATE reminders r SET chat_id = m.chat_id, telegram_message_id = m.telegram_message_id
             FROM messages m WHERE m.id = r.message_id
            """
        )
    )
    op.execute("ALTER TABLE reminders ALTER COLUMN chat_id SET NOT NULL")
    op.execute("ALTER TABLE reminders ALTER COLUMN telegram_message_id SET NOT NULL")

    op.execute("ALTER TABLE events DROP CONSTRAINT events_message_id_fkey")
    op.execute("ALTER TABLE reminders DROP CONSTRAINT reminders_message_id_fkey")

    op.execute("ALTER TABLE messages DROP CONSTRAINT messages_pkey")
    op.execute("ALTER TABLE messages ADD PRIMARY KEY (chat_id, telegram_message_id)")

    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE events ADD CONSTRAINT events_chat_id_telegram_message_id_fkey
             FOREIGN KEY (chat_id, telegram_message_id)
             REFERENCES messages(chat_id, telegram_message_id) ON DELETE CASCADE
            """
        )
    )
    op.execute(
        textwrap.dedent(
            """\
            ALTER TABLE reminders ADD CONSTRAINT reminders_chat_id_telegram_message_id_fkey
             FOREIGN KEY (chat_id, telegram_message_id)
             REFERENCES messages(chat_id, telegram_message_id) ON DELETE CASCADE
            """
        )
    )

    op.execute("DROP INDEX events_message_idx")
    op.execute("DROP INDEX events_open_idx")
    op.execute("ALTER TABLE events DROP COLUMN message_id")
    op.execute("CREATE INDEX events_message_idx ON events (chat_id, telegram_message_id)")
    op.execute(
        textwrap.dedent(
            """\
            CREATE INDEX events_open_idx ON events (chat_id)
             WHERE finished_at IS NULL AND started_at IS NOT NULL
            """
        )
    )
    op.execute("ALTER TABLE reminders DROP COLUMN message_id")

    op.execute("ALTER TABLE messages DROP CONSTRAINT messages_channel_message_key")
    op.execute("ALTER TABLE messages DROP CONSTRAINT messages_channel_id_fkey")
    op.execute("ALTER TABLE messages DROP COLUMN id")
    op.execute("ALTER TABLE messages DROP COLUMN channel_id")

    op.drop_table("channels")
    op.execute("ALTER TABLE users RENAME COLUMN id TO telegram_user_id")
