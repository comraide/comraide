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
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import text
from sqlalchemy.types import DateTime


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"

    id:             Mapped[int]        = mapped_column(BigInteger, primary_key=True)
    language_code:  Mapped[str | None] = mapped_column(String(32), nullable=True)
    username:       Mapped[str | None] = mapped_column(String(32), nullable=True)
    first_name:     Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_name:      Mapped[str | None] = mapped_column(String(64), nullable=True)
    blocked_at:     Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChannelRow(Base):
    __tablename__ = "channels"

    id:          Mapped[int]        = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    user_id:     Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    type:        Mapped[str]        = mapped_column(String(16), nullable=False)
    external_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at:  Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable       = False,
        server_default = text("now()"),
    )

    __table_args__ = (
        CheckConstraint("type IN ('telegram', 'web')", name="channels_type_check"),
        UniqueConstraint("type", "external_id", name="channels_type_external_key"),
        UniqueConstraint("user_id", "type", name="channels_user_type_key"),
    )


class MessageRow(Base):
    __tablename__ = "messages"

    id:                  Mapped[int]        = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    channel_id:          Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("channels.id", ondelete="RESTRICT"),
        nullable=False,
    )
    external_id:         Mapped[int]        = mapped_column(BigInteger, nullable=False)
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
    in_reply_to_id:      Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=True,
    )
    meta:                Mapped[dict[str, object] | None] = mapped_column(
        # none_as_null: an unassigned or None metadata is a SQL NULL, never the
        # JSON-encoded null - the object check constraint counts on it.
        JSONB(none_as_null=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("direction IN ('inbound', 'outbound')", name="messages_direction_check"),
        CheckConstraint(
            "status IN ('pending', 'ready', 'ignored', 'failed')", name="messages_status_check"
        ),
        CheckConstraint(
            "meta IS NULL OR jsonb_typeof(meta) = 'object'", name="messages_meta_object_check"
        ),
        UniqueConstraint(
            "channel_id", "external_id", name="messages_channel_message_key"
        ),
    )


class ReminderRow(Base):
    __tablename__ = "reminders"

    id:          Mapped[int]        = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    message_id:  Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id:     Mapped[int]        = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    body:        Mapped[str]        = mapped_column(Text, nullable=False)
    cron:        Mapped[str | None] = mapped_column(String(100), nullable=True)
    next_fire_at: Mapped[datetime]  = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    timezone:    Mapped[str]        = mapped_column(String(64), nullable=False)
    status:      Mapped[str]        = mapped_column(String(16), nullable=False)
    created_at:  Mapped[datetime]   = mapped_column(
        DateTime(timezone=True),
        nullable       = False,
        server_default = text("now()"),
    )

    __table_args__ = (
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
        ForeignKey("users.id", ondelete="RESTRICT"),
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

    id:          Mapped[int]               = mapped_column(
        BigInteger,
        Identity(always=True),
        primary_key=True,
    )
    message_id:  Mapped[int]               = mapped_column(
        BigInteger,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_id:   Mapped[int | None]        = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable=True,
    )
    tags:        Mapped[list[str]]         = mapped_column(ARRAY(Text), nullable=False)
    event_date:  Mapped[date]              = mapped_column(Date, nullable=False)
    data:        Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable       = False,
        default        = dict,
        server_default = text("'{}'::jsonb"),
    )
    started_at:  Mapped[datetime | None]   = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finished_at: Mapped[datetime | None]   = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finish_label: Mapped[str | None]       = mapped_column(String(64), nullable=True)

    __table_args__ = (
        CheckConstraint("cardinality(tags) >= 1", name="events_tags_nonempty_check"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="events_data_object_check"),
        CheckConstraint(
            "(started_at IS NULL) = (finish_label IS NULL)",
            name="events_ongoing_shape_check",
        ),
        Index("events_message_idx", "message_id"),
        Index("events_parent_idx",  "parent_id"),
        Index("events_date_idx",    "event_date"),
        Index(
            "events_open_idx",
            "message_id",
            postgresql_where=text("finished_at IS NULL AND started_at IS NOT NULL"),
        ),
    )
