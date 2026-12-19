"""SQLAlchemy row mappings mirroring the domain aggregates.

These rows are the persistence-mapped form of the journal entities; they never
leave the infrastructure layer. Repository implementations translate them into
domain value objects at the port boundary.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import text
from sqlalchemy.types import DateTime


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"

    telegram_user_id: Mapped[int]        = mapped_column(BigInteger, primary_key=True)
    language_code:    Mapped[str | None] = mapped_column(String(32), nullable=True)
    username:         Mapped[str | None] = mapped_column(String(32), nullable=True)
    first_name:       Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_name:        Mapped[str | None] = mapped_column(String(64), nullable=True)


class MessageRow(Base):
    __tablename__ = "messages"

    chat_id:             Mapped[int]        = mapped_column(BigInteger, primary_key=True)
    telegram_message_id: Mapped[int]        = mapped_column(BigInteger, primary_key=True)
    user_id:             Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    direction:           Mapped[str]        = mapped_column(String(16), nullable=False)
    body:                Mapped[str]        = mapped_column(Text, nullable=False)
    sent_at:             Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    source_changed_at:   Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    last_update_id:      Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    timezone:            Mapped[str]        = mapped_column(String(64), nullable=False)
    status:              Mapped[str]        = mapped_column(String(16), nullable=False)
    generation:          Mapped[int]        = mapped_column(
        Integer,
        nullable       = False,
        default        = 0,
        server_default = "0",
    )
    reminder_id:         Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("reminders.id", ondelete="SET NULL"),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("direction IN ('inbound', 'outbound')", name="messages_direction_check"),
        CheckConstraint(
            "status IN ('pending', 'ready', 'ignored', 'failed')", name="messages_status_check"
        ),
    )


class ReminderRow(Base):
    __tablename__ = "reminders"

    id:                  Mapped[int]        = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    chat_id:             Mapped[int]        = mapped_column(BigInteger, nullable=False)
    telegram_message_id: Mapped[int]        = mapped_column(BigInteger, nullable=False)
    user_id:             Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_user_id", ondelete="RESTRICT"),
        nullable=False,
    )
    body:                Mapped[str]        = mapped_column(Text, nullable=False)
    cron:                Mapped[str | None] = mapped_column(String(100), nullable=True)
    next_fire_at:        Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    timezone:            Mapped[str]        = mapped_column(String(64), nullable=False)
    status:              Mapped[str]        = mapped_column(String(16), nullable=False)
    created_at:          Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable       = False,
        server_default = text("now()"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["chat_id", "telegram_message_id"],
            ["messages.chat_id", "messages.telegram_message_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('active', 'cancelled', 'completed')", name="reminders_status_check"
        ),
        Index(
            "reminders_due_idx",
            "next_fire_at",
            postgresql_where=text("status = 'active'"),
        ),
    )


class AdminRow(Base):
    __tablename__ = "admins"

    id:            Mapped[int]      = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    email:         Mapped[str]      = mapped_column(String(320), nullable=False, unique=True)
    password_hash: Mapped[str]      = mapped_column(String(256), nullable=False)
    created_at:    Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable       = False,
        server_default = text("now()"),
    )


class UserFactRow(Base):
    __tablename__ = "user_facts"

    user_id:    Mapped[int]      = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_user_id", ondelete="RESTRICT"),
        primary_key=True,
    )
    name:       Mapped[str]      = mapped_column(String(64), primary_key=True)
    value:      Mapped[str]      = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable       = False,
        server_default = text("now()"),
    )


class EventRow(Base):
    __tablename__ = "events"

    id:                  Mapped[int]               = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    chat_id:             Mapped[int]               = mapped_column(BigInteger, nullable=False)
    telegram_message_id: Mapped[int]               = mapped_column(BigInteger, nullable=False)
    parent_id:           Mapped[int | None]        = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable=True,
    )
    tags:                Mapped[list[str]]         = mapped_column(ARRAY(Text), nullable=False)
    event_date:          Mapped[date]              = mapped_column(Date, nullable=False)
    data:                Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable       = False,
        default        = dict,
        server_default = text("'{}'::jsonb"),
    )
    started_at:          Mapped[datetime | None]   = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finished_at:         Mapped[datetime | None]   = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finish_label:        Mapped[str | None]        = mapped_column(String(64), nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["chat_id", "telegram_message_id"],
            ["messages.chat_id", "messages.telegram_message_id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("cardinality(tags) >= 1", name="events_tags_nonempty_check"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="events_data_object_check"),
        CheckConstraint(
            "(started_at IS NULL) = (finish_label IS NULL)",
            name="events_ongoing_shape_check",
        ),
        Index("events_message_idx", "chat_id", "telegram_message_id"),
        Index("events_parent_idx",  "parent_id"),
        Index("events_date_idx",    "event_date"),
        Index(
            "events_open_idx",
            "chat_id",
            postgresql_where=text("finished_at IS NULL AND started_at IS NOT NULL"),
        ),
    )
