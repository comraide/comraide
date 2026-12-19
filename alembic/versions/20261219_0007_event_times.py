"""events gain ongoing-activity instants and a finish-button label

Revision ID: 0007_event_times
Revises: 0006_user_facts
Create Date: 2026-12-19

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision:      str          = "0007_event_times"
down_revision: str | None   = "0006_user_facts"
branch_labels: Sequence[str] | None = None
depends_on:    Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("started_at",    sa.DateTime(timezone=True),  nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("finished_at",   sa.DateTime(timezone=True),  nullable=True),
    )
    op.add_column(
        "events",
        sa.Column("finish_label",  sa.String(length=64),        nullable=True),
    )
    op.create_check_constraint(
        "events_ongoing_shape_check",
        "events",
        "(started_at IS NULL) = (finish_label IS NULL)",
    )
    op.create_index(
        "events_open_idx",
        "events",
        ["chat_id"],
        postgresql_where=sa.text("finished_at IS NULL AND started_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("events_open_idx", table_name="events")
    op.drop_constraint("events_ongoing_shape_check", "events", type_="check")
    op.drop_column("events", "finish_label")
    op.drop_column("events", "finished_at")
    op.drop_column("events", "started_at")
