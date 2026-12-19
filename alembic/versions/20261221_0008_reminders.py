"""reminders table and the notification foreign key on messages

Revision ID: 0008_reminders
Revises: 0007_event_times
Create Date: 2026-12-21

Reminders are never deleted in application flows: cancellation and completion
are status writes, so the notification log on ``messages.reminder_id`` keeps
pointing at existing rows. The SET NULL rule is a safety net only.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0008_reminders"
down_revision: str | None   = "0007_event_times"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reminders",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), primary_key=True),
        sa.Column("chat_id",             sa.BigInteger(),            nullable=False),
        sa.Column("telegram_message_id", sa.BigInteger(),            nullable=False),
        sa.Column("user_id",             sa.BigInteger(),            nullable=False),
        sa.Column("body",                sa.Text(),                  nullable=False),
        sa.Column("cron",                sa.String(length=100),      nullable=True),
        sa.Column("next_fire_at",        sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone",            sa.String(length=64),       nullable=False),
        sa.Column("status",              sa.String(length=16),       nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable       = False,
            server_default = sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["chat_id", "telegram_message_id"],
            ["messages.chat_id", "messages.telegram_message_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.telegram_user_id"],
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'cancelled', 'completed')",
            name="reminders_status_check",
        ),
    )
    op.create_index(
        "reminders_due_idx",
        "reminders",
        ["next_fire_at"],
        postgresql_where=sa.text("status = 'active'"),
    )
    op.add_column(
        "messages",
        sa.Column("reminder_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "messages_reminder_id_fkey",
        "messages",
        "reminders",
        ["reminder_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("messages_reminder_id_fkey", "messages", type_="foreignkey")
    op.drop_column("messages", "reminder_id")
    op.drop_index("reminders_due_idx", table_name="reminders")
    op.drop_table("reminders")
