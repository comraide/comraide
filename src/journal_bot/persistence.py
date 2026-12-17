import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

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
    delete,
    event,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import text
from sqlalchemy.sql.expression import select
from sqlalchemy.types import DateTime

from journal_bot.dates import ensure_aware_utc
from journal_bot.i18n import normalize_language_code
from journal_bot.logformat import truncate_content


class Base(DeclarativeBase):
    pass


class Direction(StrEnum):
    INBOUND  = "inbound"
    OUTBOUND = "outbound"


class MessageStatus(StrEnum):
    PENDING = "pending"
    READY   = "ready"
    IGNORED = "ignored"
    FAILED  = "failed"


class RetryOutcome(StrEnum):
    REQUEUED          = "requeued"
    TARGET_MISSING    = "target_missing"
    TARGET_NOT_FAILED = "target_not_failed"
    NO_TARGET         = "no_target"


class UserRow(Base):
    __tablename__ = "users"

    telegram_user_id: Mapped[int]        = mapped_column(BigInteger, primary_key=True)
    language_code:    Mapped[str | None] = mapped_column(String(32), nullable=True)


class MessageRow(Base):
    __tablename__ = "messages"

    chat_id:             Mapped[int]               = mapped_column(BigInteger, primary_key=True)
    telegram_message_id: Mapped[int]               = mapped_column(BigInteger, primary_key=True)
    user_id:             Mapped[int]               = mapped_column(
        BigInteger,
        ForeignKey("users.telegram_user_id", ondelete="RESTRICT"),
        nullable = False,
    )
    direction:           Mapped[str]               = mapped_column(String(16), nullable=False)
    body:                Mapped[str]               = mapped_column(Text, nullable=False)
    sent_at:             Mapped[datetime]          = mapped_column(
        DateTime(timezone=True),
        nullable = False,
    )
    source_changed_at:   Mapped[datetime]          = mapped_column(
        DateTime(timezone=True),
        nullable = False,
    )
    last_update_id:      Mapped[int | None]        = mapped_column(BigInteger, nullable=True)
    timezone:            Mapped[str]               = mapped_column(String(64), nullable=False)
    status:              Mapped[str]               = mapped_column(String(16), nullable=False)
    generation:          Mapped[int]               = mapped_column(
        Integer,
        nullable       = False,
        default        = 0,
        server_default = "0",
    )

    __table_args__ = (
        CheckConstraint("direction IN ('inbound', 'outbound')", name="messages_direction_check"),
        CheckConstraint(
            "status IN ('pending', 'ready', 'ignored', 'failed')", name="messages_status_check"
        ),
    )


class EventRow(Base):
    __tablename__ = "events"

    id:                  Mapped[int]               = mapped_column(
        BigInteger,
        Identity(always = True),
        primary_key = True,
    )
    chat_id:             Mapped[int]               = mapped_column(BigInteger, nullable=False)
    telegram_message_id: Mapped[int]               = mapped_column(BigInteger, nullable=False)
    parent_id:           Mapped[int | None]        = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable = True,
    )
    tags:                Mapped[list[str]]         = mapped_column(ARRAY(Text), nullable=False)
    event_date:          Mapped[date]              = mapped_column(Date, nullable=False)
    data:                Mapped[dict[str, object]] = mapped_column(
        JSONB,
        nullable       = False,
        default        = dict,
        server_default = text("'{}'::jsonb"),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["chat_id", "telegram_message_id"],
            ["messages.chat_id", "messages.telegram_message_id"],
            ondelete = "CASCADE",
        ),
        CheckConstraint("cardinality(tags) >= 1", name="events_tags_nonempty_check"),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="events_data_object_check"),
        Index("events_message_idx", "chat_id", "telegram_message_id"),
        Index("events_parent_idx", "parent_id"),
        Index("events_date_idx", "event_date"),
    )


@dataclass(frozen=True, slots=True)
class EventChildInput:
    tags:       list[str]
    event_date: date
    data:       dict[str, object]


@dataclass(frozen=True, slots=True)
class EventInput:
    tags:       list[str]
    event_date: date
    data:       dict[str, object]
    children:   list[EventChildInput]


@dataclass(frozen=True, slots=True)
class InboundObservation:
    chat_id:             int
    user_id:             int
    telegram_message_id: int
    body:                str
    sent_at:             datetime
    source_changed_at:   datetime
    update_id:           int | None
    timezone:            str
    language_code:       str | None
    reply_to_message_id: int | None


@dataclass(frozen=True, slots=True)
class InboundUpsertResult:
    chat_id:             int
    user_id:             int
    telegram_message_id: int
    body:                str
    generation:          int
    is_command:          bool
    content_changed:     bool
    locale:              str
    retry_outcome:       RetryOutcome | None


@dataclass(frozen=True, slots=True)
class PendingMessage:
    chat_id:             int
    user_id:             int
    telegram_message_id: int
    body:                str
    sent_at:             datetime
    timezone:            str
    locale:              str
    generation:          int


@dataclass(frozen=True, slots=True)
class OutboundObservation:
    chat_id:             int
    user_id:             int
    telegram_message_id: int
    body:                str
    sent_at:             datetime
    timezone:            str


_COMMAND_RE = re.compile(r"^/([A-Za-z0-9_]+)(?:@[A-Za-z0-9_]+)?(?:\s|$)")


def command_name(body: str) -> str | None:
    match = _COMMAND_RE.match(body.strip())
    if match is None:
        return None
    return match.group(1).lower()


def _is_exact_retry(body: str) -> bool:
    parts = body.strip().split()
    if len(parts) != 1:
        return False
    name = command_name(parts[0])
    return name == "retry"


sql_logger = logging.getLogger("journal_bot.sql")


def _format_sql_parameters(parameters: object) -> str:
    if parameters is None:
        return "-"
    if isinstance(parameters, dict):
        pairs = [f"{key}={truncate_content(str(value))}" for key, value in parameters.items()]
        return "{" + ", ".join(pairs) + "}"
    if isinstance(parameters, (list, tuple)):
        if parameters and isinstance(parameters[0], (list, tuple, dict)):
            rendered = [_format_sql_parameters(group) for group in parameters[:2]]
            suffix   = f" ... (+{len(parameters) - 2} more)" if len(parameters) > 2 else ""
            return "[" + "; ".join(rendered) + "]" + suffix
        return "(" + ", ".join(truncate_content(str(value)) for value in parameters) + ")"
    return truncate_content(str(parameters))


def _log_before_cursor_execute(
    connection:  object,
    cursor:      object,
    statement:   str,
    parameters:  object,
    context:     object,
    executemany: bool,
) -> None:
    if not sql_logger.isEnabledFor(logging.DEBUG):
        return
    collapsed = " ".join(statement.split())
    sql_logger.debug("sql=%s params=%s", collapsed, _format_sql_parameters(parameters))


def create_engine_for_url(database_url: str, *, pool_size: int = 5) -> AsyncEngine:
    engine = create_async_engine(
        database_url,
        echo          = False,
        pool_size     = pool_size,
        pool_pre_ping = True,
    )
    event.listen(engine.sync_engine, "before_cursor_execute", _log_before_cursor_execute)
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def _ensure_user(
    session: AsyncSession,
    *,
    user_id:         int,
    language_code:   str | None,
    update_language: bool,
) -> None:
    statement = pg_insert(UserRow).values(
        telegram_user_id = user_id,
        language_code    = language_code,
    )
    if update_language:
        statement = statement.on_conflict_do_update(
            index_elements = [UserRow.telegram_user_id],
            set_           = {"language_code": statement.excluded.language_code},
        )
    else:
        statement = statement.on_conflict_do_nothing()
    await session.execute(statement)


async def _delete_events(
    session: AsyncSession,
    *,
    chat_id:             int,
    telegram_message_id: int,
) -> None:
    await session.execute(
        delete(EventRow).where(
            EventRow.chat_id == chat_id,
            EventRow.telegram_message_id == telegram_message_id,
        )
    )


async def _requeue_failed_target(
    session: AsyncSession,
    *,
    chat_id:             int,
    user_id:             int,
    telegram_message_id: int | None,
) -> RetryOutcome:
    if telegram_message_id is None:
        return RetryOutcome.NO_TARGET
    target = await session.scalar(
        select(MessageRow)
        .where(
            MessageRow.chat_id == chat_id,
            MessageRow.user_id == user_id,
            MessageRow.telegram_message_id == telegram_message_id,
            MessageRow.direction == Direction.INBOUND.value,
        )
        .with_for_update()
    )
    if target is None:
        return RetryOutcome.TARGET_MISSING
    if target.status != MessageStatus.FAILED.value:
        return RetryOutcome.TARGET_NOT_FAILED
    await _delete_events(
        session,
        chat_id             = chat_id,
        telegram_message_id = telegram_message_id,
    )
    target.status = MessageStatus.PENDING.value
    target.generation += 1
    return RetryOutcome.REQUEUED


async def upsert_inbound(
    session: AsyncSession, observation: InboundObservation
) -> InboundUpsertResult:
    """Insert or update one inbound message and serialize concurrent writes by row lock."""
    sent_at           = ensure_aware_utc(observation.sent_at)
    source_changed_at = ensure_aware_utc(observation.source_changed_at)
    name              = command_name(observation.body)
    is_command        = name is not None
    initial_status    = MessageStatus.IGNORED.value if is_command else MessageStatus.PENDING.value

    await _ensure_user(
        session,
        user_id         = observation.user_id,
        language_code   = observation.language_code,
        update_language = True,
    )
    inserted = await session.scalar(
        pg_insert(MessageRow)
        .values(
            chat_id             = observation.chat_id,
            telegram_message_id = observation.telegram_message_id,
            user_id             = observation.user_id,
            direction           = Direction.INBOUND.value,
            body                = observation.body,
            sent_at             = sent_at,
            source_changed_at   = source_changed_at,
            last_update_id      = observation.update_id,
            timezone            = observation.timezone,
            status              = initial_status,
            generation          = 1,
        )
        .on_conflict_do_nothing()
        .returning(MessageRow.chat_id)
    )
    row      = await session.scalar(
        select(MessageRow)
        .where(
            MessageRow.chat_id == observation.chat_id,
            MessageRow.telegram_message_id == observation.telegram_message_id,
        )
        .with_for_update()
    )
    if row is None:
        raise RuntimeError("inbound insert conflict row disappeared")

    content_changed = inserted is not None
    if inserted is None:
        incoming_update_id = observation.update_id if observation.update_id is not None else -1
        existing_update_id = row.last_update_id if row.last_update_id is not None else -1
        is_newer           = source_changed_at > ensure_aware_utc(row.source_changed_at) or (
            source_changed_at == ensure_aware_utc(row.source_changed_at)
            and incoming_update_id > existing_update_id
        )
        if not is_newer:
            return InboundUpsertResult(
                chat_id             = observation.chat_id,
                user_id             = row.user_id,
                telegram_message_id = observation.telegram_message_id,
                body                = row.body,
                generation          = row.generation,
                is_command          = command_name(row.body) is not None,
                content_changed     = False,
                locale              = normalize_language_code(observation.language_code),
                retry_outcome       = None,
            )

        row.source_changed_at = source_changed_at
        row.last_update_id    = observation.update_id
        if row.body != observation.body:
            content_changed = True
            row.body        = observation.body
            row.generation += 1
            await _delete_events(
                session,
                chat_id             = observation.chat_id,
                telegram_message_id = observation.telegram_message_id,
            )
            row.status = MessageStatus.IGNORED.value if is_command else MessageStatus.PENDING.value

    retry_outcome = None
    if content_changed and is_command and _is_exact_retry(observation.body):
        retry_outcome = await _requeue_failed_target(
            session,
            chat_id             = observation.chat_id,
            user_id             = observation.user_id,
            telegram_message_id = observation.reply_to_message_id,
        )

    await session.flush()
    return InboundUpsertResult(
        chat_id             = observation.chat_id,
        user_id             = row.user_id,
        telegram_message_id = observation.telegram_message_id,
        body                = observation.body if content_changed else row.body,
        generation          = row.generation,
        is_command          = is_command,
        content_changed     = content_changed,
        locale              = normalize_language_code(observation.language_code),
        retry_outcome       = retry_outcome,
    )


async def next_pending(session: AsyncSession) -> PendingMessage | None:
    result = await session.execute(
        select(MessageRow, UserRow)
        .join(UserRow, UserRow.telegram_user_id == MessageRow.user_id)
        .where(
            MessageRow.status == MessageStatus.PENDING.value,
            MessageRow.direction == Direction.INBOUND.value,
        )
        .order_by(MessageRow.source_changed_at, MessageRow.telegram_message_id)
        .limit(1)
    )
    pair = result.first()
    if pair is None:
        return None
    row, user = pair
    return PendingMessage(
        chat_id             = row.chat_id,
        user_id             = row.user_id,
        telegram_message_id = row.telegram_message_id,
        body                = row.body,
        sent_at             = ensure_aware_utc(row.sent_at),
        timezone            = row.timezone,
        locale              = normalize_language_code(user.language_code),
        generation          = row.generation,
    )


async def apply_extraction_result(
    session: AsyncSession,
    *,
    chat_id:             int,
    telegram_message_id: int,
    generation:          int,
    events:              list[EventInput],
) -> bool:
    status  = MessageStatus.READY.value if events else MessageStatus.IGNORED.value
    applied = await session.scalar(
        update(MessageRow)
        .where(
            MessageRow.chat_id == chat_id,
            MessageRow.telegram_message_id == telegram_message_id,
            MessageRow.generation == generation,
            MessageRow.status == MessageStatus.PENDING.value,
        )
        .values(status = status)
        .returning(MessageRow.chat_id)
    )
    if applied is None:
        return False
    await _delete_events(
        session,
        chat_id             = chat_id,
        telegram_message_id = telegram_message_id,
    )
    for event_input in events:
        parent = EventRow(
            chat_id             = chat_id,
            telegram_message_id = telegram_message_id,
            parent_id           = None,
            tags                = event_input.tags,
            event_date          = event_input.event_date,
            data                = event_input.data,
        )
        session.add(parent)
        await session.flush()
        for child_input in event_input.children:
            session.add(
                EventRow(
                    chat_id             = chat_id,
                    telegram_message_id = telegram_message_id,
                    parent_id           = parent.id,
                    tags                = child_input.tags,
                    event_date          = child_input.event_date,
                    data                = child_input.data,
                )
            )
    await session.flush()
    return True


async def apply_extraction_failure(
    session: AsyncSession,
    *,
    chat_id:             int,
    telegram_message_id: int,
    generation:          int,
) -> bool:
    applied = await session.scalar(
        update(MessageRow)
        .where(
            MessageRow.chat_id == chat_id,
            MessageRow.telegram_message_id == telegram_message_id,
            MessageRow.generation == generation,
            MessageRow.status == MessageStatus.PENDING.value,
        )
        .values(status = MessageStatus.FAILED.value)
        .returning(MessageRow.chat_id)
    )
    return applied is not None


async def record_outbound(session: AsyncSession, observation: OutboundObservation) -> None:
    sent_at = ensure_aware_utc(observation.sent_at)
    await _ensure_user(
        session,
        user_id         = observation.user_id,
        language_code   = None,
        update_language = False,
    )
    await session.execute(
        pg_insert(MessageRow)
        .values(
            chat_id             = observation.chat_id,
            telegram_message_id = observation.telegram_message_id,
            user_id             = observation.user_id,
            direction           = Direction.OUTBOUND.value,
            body                = observation.body,
            sent_at             = sent_at,
            source_changed_at   = sent_at,
            last_update_id      = None,
            timezone            = observation.timezone,
            status              = MessageStatus.IGNORED.value,
            generation          = 0,
        )
        .on_conflict_do_nothing()
    )


async def distinct_tags_since(
    session: AsyncSession,
    *,
    user_id: int,
    since:   date,
) -> list[str]:
    """Distinct tags on this user's events with event_date within the recent window."""
    rows = await session.scalars(
        select(EventRow.tags)
        .select_from(EventRow)
        .join(
            MessageRow,
            (MessageRow.chat_id == EventRow.chat_id)
            & (MessageRow.telegram_message_id == EventRow.telegram_message_id),
        )
        .where(
            MessageRow.user_id == user_id,
            MessageRow.status == MessageStatus.READY.value,
            MessageRow.direction == Direction.INBOUND.value,
            EventRow.event_date >= since,
        )
    )
    return sorted({tag for tags in rows.all() for tag in tags})
