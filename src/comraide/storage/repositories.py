"""SQLAlchemy implementations of the persistence ports.

The module-level functions carry the intricate intake and concurrency logic;
thin repository classes adapt them to the domain port protocols and a
SqlUnitOfWork scopes one atomic operation.
"""

import functools
from collections.abc import Callable, Coroutine
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import ParamSpec, TypeVar

from sqlalchemy import ColumnElement, Row, Select, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.dates import ensure_aware_utc
from comraide.core.domain.journal import (
    AnswerReference,
    Direction,
    EventInput,
    InboundObservation,
    InboundUpsertResult,
    MessageStatus,
    OngoingEvent,
    OutboundObservation,
    OwnedInboundMessage,
    PendingMessage,
    RetryOutcome,
    command_name,
)
from comraide.core.domain.memory import FactInput, UserFact
from comraide.core.domain.ports import (
    AdminRepository,
    ChannelRepository,
    JournalRepository,
    MemoryRepository,
    PersistenceError,
    ReminderRepository,
    ReportingRepository,
    UserRepository,
)
from comraide.core.domain.reminders import Reminder, ReminderInput, ReminderStatus
from comraide.core.domain.reporting import (
    AdminAccount,
    KeySum,
    ListedEvent,
    StatsSummary,
    StoredEvent,
    TranscriptEntry,
    TranscriptMessage,
    UserSummary,
)
from comraide.core.shared.i18n import normalize_language_code
from comraide.storage.models import (
    AdminRow,
    ChannelRow,
    EventRow,
    MessageRow,
    ReminderRow,
    UserFactRow,
    UserRow,
)

MAX_SUM_KEYS = 20


P = ParamSpec("P")
R = TypeVar("R")


def _translates_persistence_errors[**P, R](
    method: Callable[P, Coroutine[object, object, R]],
) -> Callable[P, Coroutine[object, object, R]]:
    """Convert SQLAlchemy failures into the domain PersistenceError at the port."""

    @functools.wraps(method)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await method(*args, **kwargs)
        except SQLAlchemyError as exc:
            raise PersistenceError(type(exc).__name__) from exc

    return wrapper


def _is_exact_retry(body: str) -> bool:
    parts = body.strip().split()
    if len(parts) != 1:
        return False
    name = command_name(parts[0])
    return name == "retry"


async def _ensure_user(
    session: AsyncSession,
    *,
    user_id: int,
    language_code: str | None,
    update_language: bool,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> None:
    statement = pg_insert(UserRow).values(
        id=user_id,
        language_code=language_code,
        username=username,
        first_name=first_name,
        last_name=last_name,
    )
    # Identity columns mirror the latest observation unconditionally, including
    # removal: a username the user deleted overwrites back to NULL.
    identity = {
        "username":   statement.excluded.username,
        "first_name": statement.excluded.first_name,
        "last_name":  statement.excluded.last_name,
    }
    if update_language:
        # Identity columns mirror the latest observation unconditionally, while
        # automatic language sources only fill an empty preference: a manually
        # set language is never overwritten because it is never NULL afterwards.
        # The fill-only-if-empty rule lives in the column expression, not the
        # update condition, so identity refresh is never blocked by it.
        statement = statement.on_conflict_do_update(
            index_elements=[UserRow.id],
            set_=identity
            | {
                "language_code": func.coalesce(
                    UserRow.language_code, statement.excluded.language_code
                )
            },
        )
    else:
        statement = statement.on_conflict_do_nothing()
    await session.execute(statement)


async def upsert_user_identity(
    session: AsyncSession,
    *,
    user_id: int,
    username: str | None,
    first_name: str | None,
    last_name: str | None,
) -> None:
    statement = pg_insert(UserRow).values(
        id=user_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[UserRow.id],
        set_={
            "username":   statement.excluded.username,
            "first_name": statement.excluded.first_name,
            "last_name":  statement.excluded.last_name,
        },
    )
    await session.execute(statement)


async def _ensure_channel(
    session: AsyncSession,
    *,
    user_id: int,
    channel_type: str,
    external_id: int | None,
) -> int:
    """Find or create one channel of the type for the user; return its surrogate id."""
    row_id = await session.scalar(
        select(ChannelRow.id).where(
            ChannelRow.user_id == user_id,
            ChannelRow.type == channel_type,
        )
    )
    if row_id is not None:
        return int(row_id)
    inserted = await session.scalar(
        pg_insert(ChannelRow)
        .values(user_id=user_id, type=channel_type, external_id=external_id)
        .on_conflict_do_nothing(index_elements=[ChannelRow.user_id, ChannelRow.type])
        .returning(ChannelRow.id)
    )
    if inserted is not None:
        return int(inserted)
    existing = await session.scalar(
        select(ChannelRow.id).where(
            ChannelRow.user_id == user_id,
            ChannelRow.type == channel_type,
        )
    )
    if existing is None:
        raise RuntimeError("channel disappeared after insert conflict")
    return int(existing)


async def fill_language_if_empty(
    session: AsyncSession,
    *,
    user_id: int,
    language_code: str,
) -> None:
    await session.execute(
        update(UserRow)
        .where(UserRow.id == user_id)
        .where(UserRow.language_code.is_(None))
        .values(language_code=language_code)
    )


async def set_user_language(
    session: AsyncSession,
    *,
    user_id: int,
    language_code: str | None,
) -> None:
    await session.execute(
        update(UserRow)
        .where(UserRow.id == user_id)
        .values(language_code=language_code)
    )


async def _cancel_active_reminders(
    session: AsyncSession,
    *,
    message_id: int,
) -> None:
    await session.execute(
        update(ReminderRow)
        .where(
            ReminderRow.message_id == message_id,
            ReminderRow.status == ReminderStatus.ACTIVE.value,
        )
        .values(status=ReminderStatus.CANCELLED.value)
    )


async def _delete_events(
    session: AsyncSession,
    *,
    message_id: int,
) -> None:
    await session.execute(delete(EventRow).where(EventRow.message_id == message_id))


async def _requeue_failed_target(
    session: AsyncSession,
    *,
    channel_id: int,
    message_external_id: int | None,
) -> RetryOutcome:
    if message_external_id is None:
        return RetryOutcome.NO_TARGET
    # Same-channel targeting implies same-user targeting: a channel has exactly
    # one owning user, so no separate ownership check is needed.
    target = await session.scalar(
        select(MessageRow)
        .where(
            MessageRow.channel_id == channel_id,
            MessageRow.external_id == message_external_id,
            MessageRow.direction == Direction.INBOUND.value,
        )
        .with_for_update()
    )
    if target is None:
        return RetryOutcome.TARGET_MISSING
    if target.status != MessageStatus.FAILED.value:
        return RetryOutcome.TARGET_NOT_FAILED
    await _delete_events(session, message_id=target.id)
    target.status = MessageStatus.PENDING.value
    target.generation += 1
    return RetryOutcome.REQUEUED


async def upsert_inbound(
    session: AsyncSession, observation: InboundObservation
) -> InboundUpsertResult:
    """Insert or update one inbound message and serialize concurrent writes by row lock."""
    sent_at = ensure_aware_utc(observation.sent_at)
    source_changed_at = ensure_aware_utc(observation.source_changed_at)
    name = command_name(observation.body)
    is_command = name is not None
    initial_status = MessageStatus.IGNORED.value if is_command else MessageStatus.PENDING.value

    # The storage layer anchors user identity to the channel-external user id:
    # the user row's surrogate key is the sender's external identity within the
    # channel type. Session-anchored intake (web) passes the already-resolved
    # internal id, which satisfies the same contract.
    await _ensure_user(
        session,
        user_id=observation.user_external_id,
        language_code=observation.language_code,
        update_language=True,
        username=observation.username,
        first_name=observation.first_name,
        last_name=observation.last_name,
    )
    # Command and intake replies use the stored preference, which a manual
    # language choice controls; the channel-observed value is only the fallback.
    channel_id = await _ensure_channel(
        session,
        user_id=observation.user_external_id,
        channel_type=str(observation.channel_type),
        external_id=observation.channel_external_id,
    )
    stored_language = await session.scalar(
        select(UserRow.language_code).where(UserRow.id == observation.user_external_id)
    )
    effective_locale = normalize_language_code(stored_language or observation.language_code)
    inserted = await session.scalar(
        pg_insert(MessageRow)
        .values(
            channel_id=channel_id,
            external_id=observation.message_external_id,
            direction=Direction.INBOUND.value,
            body=observation.body,
            sent_at=sent_at,
            source_changed_at=source_changed_at,
            last_update_id=observation.delivery_sequence,
            timezone=observation.timezone,
            status=initial_status,
            generation=1,
        )
        .on_conflict_do_nothing()
        .returning(MessageRow.id)
    )
    row = await session.scalar(
        select(MessageRow)
        .where(
            MessageRow.channel_id == channel_id,
            MessageRow.external_id == observation.message_external_id,
        )
        .with_for_update()
    )
    if row is None:
        raise RuntimeError("inbound insert conflict row disappeared")

    content_changed = inserted is not None
    if inserted is None:
        incoming_update_id = (
            observation.delivery_sequence if observation.delivery_sequence is not None else -1
        )
        existing_update_id = row.last_update_id if row.last_update_id is not None else -1
        is_newer = source_changed_at > ensure_aware_utc(row.source_changed_at) or (
            source_changed_at == ensure_aware_utc(row.source_changed_at)
            and incoming_update_id > existing_update_id
        )
        if not is_newer:
            return InboundUpsertResult(
                message_id=row.id,
                user_id=observation.user_external_id,
                channel_type=observation.channel_type,
                channel_external_id=observation.channel_external_id,
                body=row.body,
                generation=row.generation,
                is_command=command_name(row.body) is not None,
                content_changed=False,
                locale=effective_locale,
                retry_outcome=None,
            )

        row.source_changed_at = source_changed_at
        row.last_update_id = observation.delivery_sequence
        if row.body != observation.body:
            content_changed = True
            row.body = observation.body
            row.generation += 1
            await _delete_events(session, message_id=row.id)
            # Changed text retires the message's active reminders immediately,
            # mirroring event deletion: a superseded schedule must not fire
            # while the new interpretation is still being extracted.
            await _cancel_active_reminders(session, message_id=row.id)
            row.status = MessageStatus.IGNORED.value if is_command else MessageStatus.PENDING.value

    retry_outcome = None
    if content_changed and is_command and _is_exact_retry(observation.body):
        retry_outcome = await _requeue_failed_target(
            session,
            channel_id=channel_id,
            message_external_id=observation.reply_to_external_id,
        )

    await session.flush()
    return InboundUpsertResult(
        message_id=row.id,
        user_id=observation.user_external_id,
        channel_type=observation.channel_type,
        channel_external_id=observation.channel_external_id,
        body=observation.body if content_changed else row.body,
        generation=row.generation,
        is_command=is_command,
        content_changed=content_changed,
        locale=effective_locale,
        retry_outcome=retry_outcome,
    )


async def next_pending(session: AsyncSession) -> PendingMessage | None:
    result = await session.execute(
        select(MessageRow, ChannelRow, UserRow)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .join(UserRow, UserRow.id == ChannelRow.user_id)
        .where(
            MessageRow.status == MessageStatus.PENDING.value,
            MessageRow.direction == Direction.INBOUND.value,
        )
        .order_by(MessageRow.source_changed_at, MessageRow.external_id)
        .limit(1)
    )
    pair = result.first()
    if pair is None:
        return None
    row, channel, user = pair
    return PendingMessage(
        message_id=row.id,
        user_id=channel.user_id,
        channel_type=ChannelType(channel.type),
        channel_external_id=int(channel.external_id) if channel.external_id is not None else None,
        body=row.body,
        sent_at=ensure_aware_utc(row.sent_at),
        timezone=row.timezone,
        locale=normalize_language_code(user.language_code),
        generation=row.generation,
    )


async def _open_root_id(session: AsyncSession, event_id: int | None) -> int | None:
    """Re-verify inside the completion transaction that the open event is still open.

    A finish-button callback may close it concurrently; continuations must then
    fall back to independent roots instead of attaching to a finished parent.
    """
    if event_id is None:
        return None
    row_id = await session.scalar(
        select(EventRow.id).where(
            EventRow.id == event_id,
            EventRow.started_at.is_not(None),
            EventRow.finished_at.is_(None),
        )
    )
    return int(row_id) if row_id is not None else None


async def apply_extraction_result(
    session: AsyncSession,
    *,
    message_id: int,
    generation: int,
    events: list[EventInput],
    ongoing_parent_id: int | None = None,
) -> bool:
    status = MessageStatus.READY.value if events else MessageStatus.IGNORED.value
    applied_id = await session.scalar(
        update(MessageRow)
        .where(
            MessageRow.id == message_id,
            MessageRow.generation == generation,
            MessageRow.status == MessageStatus.PENDING.value,
        )
        .values(status=status)
        .returning(MessageRow.id)
    )
    if applied_id is None:
        return False
    await _delete_events(session, message_id=int(applied_id))
    open_parent_id = await _open_root_id(session, ongoing_parent_id)
    for event_input in events:
        if event_input.continues_ongoing and open_parent_id is not None:
            # A continuation of the open activity becomes its child directly;
            # the hierarchy is exactly two levels, so its own children are
            # lifted to siblings — validation normally forbids them.
            session.add(
                EventRow(
                    message_id=int(applied_id),
                    parent_id=open_parent_id,
                    tags=event_input.tags,
                    event_date=event_input.event_date,
                    data=event_input.data,
                )
            )
            for child_input in event_input.children:
                session.add(
                    EventRow(
                        message_id=int(applied_id),
                        parent_id=open_parent_id,
                        tags=child_input.tags,
                        event_date=child_input.event_date,
                        data=child_input.data,
                    )
                )
            continue
        parent = EventRow(
            message_id=int(applied_id),
            parent_id=None,
            tags=event_input.tags,
            event_date=event_input.event_date,
            data=event_input.data,
            started_at=event_input.started_at,
            finish_label=event_input.finish_label,
        )
        session.add(parent)
        await session.flush()
        for child_input in event_input.children:
            session.add(
                EventRow(
                    message_id=int(applied_id),
                    parent_id=parent.id,
                    tags=child_input.tags,
                    event_date=child_input.event_date,
                    data=child_input.data,
                )
            )
    await session.flush()
    return True


async def apply_extraction_failure(
    session: AsyncSession,
    *,
    message_id: int,
    generation: int,
) -> bool:
    applied = await session.scalar(
        update(MessageRow)
        .where(
            MessageRow.id == message_id,
            MessageRow.generation == generation,
            MessageRow.status == MessageStatus.PENDING.value,
        )
        .values(status=MessageStatus.FAILED.value)
        .returning(MessageRow.id)
    )
    return applied is not None


async def allocate_external_id(session: AsyncSession) -> int:
    """Mint one channel-local message key for channels without an external authority.

    Telegram allocates message ids itself; web rows take theirs from a single
    PostgreSQL sequence. The values are unique and monotonic within any channel,
    which is all the transcript model requires of the channel-local key.
    """
    value = await session.scalar(text("SELECT nextval('web_external_id_seq')"))
    if value is None:
        raise RuntimeError("web external id sequence returned nothing")
    return int(value)


async def find_owned_inbound(
    session: AsyncSession,
    *,
    user_id: int,
    message_id: int,
) -> OwnedInboundMessage | None:
    """One inbound transcript row owned by the user, or None when absent or foreign."""
    result = await session.execute(
        select(MessageRow, ChannelRow)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(
            MessageRow.id == message_id,
            MessageRow.direction == Direction.INBOUND.value,
            ChannelRow.user_id == user_id,
        )
    )
    pair = result.first()
    if pair is None:
        return None
    row, channel = pair
    return OwnedInboundMessage(
        message_id=row.id,
        user_id=channel.user_id,
        channel_type=ChannelType(channel.type),
        channel_external_id=channel.external_id,
        message_external_id=row.external_id,
        body=row.body,
        sent_at=ensure_aware_utc(row.sent_at),
        timezone=row.timezone,
        status=row.status,
    )


async def delete_message_and_artifacts(session: AsyncSession, *, message_id: int) -> None:
    """Remove one message with everything its existence produced.

    Delivered reminder notifications reference their reminder rather than the
    source message, so they are collected explicitly first; the source row's
    own delete then cascades to its events (including continuation events of
    later messages, which are meaningless without their activity), its
    reminders and the system's answers through the reply link.
    """
    await session.execute(
        delete(MessageRow).where(
            MessageRow.reminder_id.in_(
                select(ReminderRow.id).where(ReminderRow.message_id == message_id)
            )
        )
    )
    await session.execute(delete(MessageRow).where(MessageRow.id == message_id))


async def record_outbound(session: AsyncSession, observation: OutboundObservation) -> None:
    sent_at = ensure_aware_utc(observation.sent_at)
    await _ensure_user(
        session,
        user_id=observation.user_id,
        language_code=None,
        update_language=False,
    )
    channel_id = await _ensure_channel(
        session,
        user_id=observation.user_id,
        channel_type=str(observation.channel_type),
        external_id=observation.channel_external_id,
    )
    await session.execute(
        pg_insert(MessageRow)
        .values(
            channel_id=channel_id,
            external_id=observation.message_external_id,
            direction=Direction.OUTBOUND.value,
            body=observation.body,
            sent_at=sent_at,
            source_changed_at=sent_at,
            last_update_id=None,
            timezone=observation.timezone,
            status=MessageStatus.IGNORED.value,
            generation=0,
            reminder_id=observation.reminder_id,
            in_reply_to_id=observation.in_reply_to_message_id,
        )
        .on_conflict_do_nothing()
    )


async def latest_answer_for(
    session: AsyncSession,
    *,
    message_id: int,
) -> AnswerReference | None:
    """The most recent outbound answer linked to one inbound message, or None."""
    result = await session.execute(
        select(MessageRow)
        .where(
            MessageRow.in_reply_to_id == message_id,
            MessageRow.direction == Direction.OUTBOUND.value,
        )
        .order_by(MessageRow.id.desc())
        .limit(1)
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None
    return AnswerReference(
        message_id=row.id,
        message_external_id=row.external_id,
        body=row.body,
    )


async def update_outbound_body(
    session: AsyncSession,
    *,
    message_id: int,
    body: str,
) -> None:
    """Rewrite one outbound row's body in place after a channel-side edit.

    The source watermark advances with the rewrite: forward polling keys on it
    to propagate in-place answer updates to open web clients.
    """
    await session.execute(
        update(MessageRow)
        .where(
            MessageRow.id == message_id,
            MessageRow.direction == Direction.OUTBOUND.value,
        )
        .values(body=body, source_changed_at=datetime.now(UTC))
    )


async def distinct_tags_since(
    session: AsyncSession,
    *,
    user_id: int,
    since: date,
) -> list[str]:
    """Distinct tags on this user's events with event_date within the recent window."""
    rows = await session.scalars(
        select(EventRow.tags)
        .select_from(EventRow)
        .join(MessageRow, MessageRow.id == EventRow.message_id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(
            ChannelRow.user_id == user_id,
            MessageRow.status == MessageStatus.READY.value,
            MessageRow.direction == Direction.INBOUND.value,
            EventRow.event_date >= since,
        )
    )
    return sorted({tag for tags in rows.all() for tag in tags})


# ---------- reporting read models ----------


def _ready_join_filters(
    user_id: int, tag: str, date_from: date, date_to: date
) -> tuple[ColumnElement[bool], ...]:
    return (
        ChannelRow.user_id == user_id,
        MessageRow.direction == Direction.INBOUND.value,
        MessageRow.status == MessageStatus.READY.value,
        EventRow.tags.contains([tag]),
        EventRow.event_date >= date_from,
        EventRow.event_date <= date_to,
    )


def _events_joined_messages() -> Select[tuple[EventRow, MessageRow]]:
    return (
        select(EventRow, MessageRow)
        .select_from(EventRow)
        .join(MessageRow, MessageRow.id == EventRow.message_id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
    )


async def list_events(
    session: AsyncSession,
    *,
    user_id: int,
    tag: str,
    date_from: date,
    date_to: date,
    limit: int = 10,
) -> tuple[list[ListedEvent], int]:
    filters = _ready_join_filters(user_id, tag, date_from, date_to)
    rows = (
        await session.execute(
            _events_joined_messages()
            .where(*filters)
            .order_by(
                EventRow.event_date.desc(),
                MessageRow.sent_at.desc(),
                MessageRow.external_id.desc(),
            )
        )
    ).all()
    events: list[ListedEvent] = []
    seen: set[int] = set()
    for event_row, message_row in rows:
        key = message_row.id
        if key in seen:
            continue
        seen.add(key)
        if len(events) < limit:
            events.append(
                ListedEvent(
                    event_date=event_row.event_date,
                    sent_at=message_row.sent_at,
                    message_external_id=message_row.external_id,
                    body=message_row.body,
                )
            )
    return events, len(seen)


async def stats_events(
    session: AsyncSession,
    *,
    user_id: int,
    tag: str,
    date_from: date,
    date_to: date,
) -> StatsSummary:
    filters = _ready_join_filters(user_id, tag, date_from, date_to)
    rows = (
        await session.execute(
            select(EventRow.data)
            .select_from(EventRow)
            .join(MessageRow, MessageRow.id == EventRow.message_id)
            .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
            .where(*filters)
        )
    ).all()
    totals: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    for (data,) in rows:
        for key, value in data.items():
            if isinstance(value, bool) or not isinstance(value, int | float):
                continue
            totals[key] = totals.get(key, Decimal(0)) + Decimal(str(value))
            counts[key] = counts.get(key, 0) + 1
    keys = sorted(totals)[:MAX_SUM_KEYS]
    sums = [KeySum(key=key, total=totals[key], count=counts[key]) for key in keys]
    return StatsSummary(count=len(rows), sums=sums)


_UserSummaryTuple = tuple[int, str | None, str | None, str | None, str | None, int, datetime | None]


def _user_summary_query() -> Select[_UserSummaryTuple]:
    message_count = (
        select(func.count())
        .select_from(MessageRow)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(ChannelRow.user_id == UserRow.id)
        .correlate(UserRow)
        .scalar_subquery()
    )
    return select(
        UserRow.id,
        UserRow.language_code,
        UserRow.username,
        UserRow.first_name,
        UserRow.last_name,
        message_count.label("message_count"),
        UserRow.blocked_at,
    )


def _to_user_summary(row: Row[_UserSummaryTuple]) -> UserSummary:
    return UserSummary(
        user_id=row.id,
        language_code=row.language_code,
        username=row.username,
        first_name=row.first_name,
        last_name=row.last_name,
        message_count=row.message_count,
        blocked_at=ensure_aware_utc(row.blocked_at) if row.blocked_at is not None else None,
    )


async def list_users_with_counts(session: AsyncSession) -> list[UserSummary]:
    rows = await session.execute(_user_summary_query().order_by(UserRow.id))
    return [_to_user_summary(row) for row in rows]


async def user_summary(session: AsyncSession, *, user_id: int) -> UserSummary | None:
    row = (await session.execute(_user_summary_query().where(UserRow.id == user_id))).first()
    return _to_user_summary(row) if row is not None else None


async def transcript_page(
    session: AsyncSession,
    *,
    user_id: int,
    page: int,
    per_page: int,
) -> tuple[list[TranscriptEntry], int]:
    total = (
        await session.execute(
            select(func.count())
            .select_from(MessageRow)
            .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
            .where(ChannelRow.user_id == user_id)
        )
    ).scalar_one()
    offset = (page - 1) * per_page
    rows = await session.execute(
        select(MessageRow)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(ChannelRow.user_id == user_id)
        .order_by(MessageRow.sent_at, MessageRow.external_id)
        .offset(offset)
        .limit(per_page)
    )
    messages = list(rows.scalars())

    events_by_key: dict[int, list[StoredEvent]] = {}
    if messages:
        keys = [message.id for message in messages]
        event_rows = await session.execute(
            select(EventRow).where(EventRow.message_id.in_(keys)).order_by(EventRow.id)
        )
        for event in event_rows.scalars():
            events_by_key.setdefault(event.message_id, []).append(
                StoredEvent(
                    id=event.id,
                    parent_id=event.parent_id,
                    tags=list(event.tags),
                    event_date=event.event_date,
                    data=dict(event.data),
                    started_at=(
                        ensure_aware_utc(event.started_at)
                        if event.started_at is not None
                        else None
                    ),
                    finished_at=(
                        ensure_aware_utc(event.finished_at)
                        if event.finished_at is not None
                        else None
                    ),
                )
            )

    entries = [
        TranscriptEntry(
            message_external_id=message.external_id,
            direction=message.direction,
            body=message.body,
            sent_at=message.sent_at,
            status=message.status,
            events=events_by_key.get(message.id, []),
        )
        for message in messages
    ]
    return entries, total


async def transcript_batch(
    session: AsyncSession,
    *,
    user_id: int,
    before_id: int | None,
    limit: int,
) -> list[TranscriptMessage]:
    conditions: list[ColumnElement[bool]] = [ChannelRow.user_id == user_id]
    if before_id is not None:
        conditions.append(MessageRow.id < before_id)
    rows = await session.execute(
        select(MessageRow, ChannelRow.type)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(*conditions)
        .order_by(MessageRow.id.desc())
        .limit(limit)
    )
    return [
        TranscriptMessage(
            id=message.id,
            direction=message.direction,
            body=message.body,
            sent_at=ensure_aware_utc(message.sent_at),
            status=message.status,
            channel_type=channel_type,
            in_reply_to_id=message.in_reply_to_id,
            source_changed_at=ensure_aware_utc(message.source_changed_at),
        )
        for message, channel_type in rows
    ]


async def transcript_after(
    session: AsyncSession,
    *,
    user_id: int,
    after_id: int,
    changed_since: datetime | None,
    limit: int,
) -> list[TranscriptMessage]:
    conditions = [MessageRow.id > after_id]
    if changed_since is not None:
        # Rows rewritten in place keep their id, so forward polling additionally
        # keys on the source watermark: anything changed after the client's last
        # seen watermark arrives again and the client merges it over its copy.
        conditions.append(MessageRow.source_changed_at > changed_since)
    rows = await session.execute(
        select(MessageRow, ChannelRow.type)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(ChannelRow.user_id == user_id, or_(*conditions))
        .order_by(MessageRow.id)
        .limit(limit)
    )
    return [
        TranscriptMessage(
            id=message.id,
            direction=message.direction,
            body=message.body,
            sent_at=ensure_aware_utc(message.sent_at),
            status=message.status,
            channel_type=channel_type,
            in_reply_to_id=message.in_reply_to_id,
            source_changed_at=ensure_aware_utc(message.source_changed_at),
        )
        for message, channel_type in rows
    ]


async def delete_user_and_artifacts(session: AsyncSession, *, user_id: int) -> bool:
    """Remove one user with everything they ever produced, in dependency order.

    Top-level foreign keys restrict deletion deliberately, so the choreography
    is explicit: transcript rows first (events, reminders and answers cascade
    from them), then memory facts, channels and finally the user row itself.
    """
    exists = await session.scalar(select(UserRow.id).where(UserRow.id == user_id))
    if exists is None:
        return False
    channel_ids = select(ChannelRow.id).where(ChannelRow.user_id == user_id)
    await session.execute(delete(MessageRow).where(MessageRow.channel_id.in_(channel_ids)))
    await session.execute(delete(UserFactRow).where(UserFactRow.user_id == user_id))
    await session.execute(delete(ChannelRow).where(ChannelRow.user_id == user_id))
    await session.execute(delete(UserRow).where(UserRow.id == user_id))
    return True


async def user_exists(session: AsyncSession, *, user_id: int) -> bool:
    return await session.get(UserRow, user_id) is not None


# ---------- admin accounts ----------


def _admin_account(row: AdminRow) -> AdminAccount:
    return AdminAccount(id=row.id, email=row.email, created_at=row.created_at)


async def list_admins(session: AsyncSession) -> list[AdminAccount]:
    rows = await session.execute(select(AdminRow).order_by(AdminRow.id))
    return [_admin_account(row) for row in rows.scalars()]


async def get_admin(session: AsyncSession, admin_id: int) -> AdminAccount | None:
    row = await session.get(AdminRow, admin_id)
    return _admin_account(row) if row is not None else None


async def get_admin_by_email(session: AsyncSession, email: str) -> tuple[AdminAccount, str] | None:
    rows = await session.execute(select(AdminRow).where(AdminRow.email == email))
    row = rows.scalars().first()
    if row is None:
        return None
    return _admin_account(row), row.password_hash


async def count_admins(session: AsyncSession) -> int:
    count_row = await session.execute(select(func.count()).select_from(AdminRow))
    return count_row.scalar_one()


async def create_admin(
    session: AsyncSession, *, email: str, password_hash: str
) -> AdminAccount | None:
    row = AdminRow(email=email, password_hash=password_hash)
    session.add(row)
    try:
        await session.flush()
    except IntegrityError:
        return None
    return _admin_account(row)


async def update_admin_password(
    session: AsyncSession, *, admin_id: int, password_hash: str
) -> bool:
    target = await session.get(AdminRow, admin_id)
    if target is None:
        return False
    target.password_hash = password_hash
    return True


async def delete_admin(session: AsyncSession, admin_id: int) -> bool:
    target = await session.get(AdminRow, admin_id)
    if target is None:
        return False
    await session.execute(delete(AdminRow).where(AdminRow.id == admin_id))
    return True


# ---------- port adapters and unit of work ----------


async def upsert_facts(
    session: AsyncSession,
    *,
    user_id: int,
    facts: list[FactInput],
) -> None:
    for fact in facts:
        statement = pg_insert(UserFactRow).values(
            user_id=user_id,
            name=fact.name,
            value=fact.value,
        )
        # A newer message wins because processing is sequential in delivery order;
        # updated_at always advances to the moment of this write.
        statement = statement.on_conflict_do_update(
            index_elements=[UserFactRow.user_id, UserFactRow.name],
            set_={"value": statement.excluded.value, "updated_at": func.now()},
        )
        await session.execute(statement)


async def list_facts(session: AsyncSession, *, user_id: int) -> list[UserFact]:
    rows = await session.scalars(
        select(UserFactRow).where(UserFactRow.user_id == user_id).order_by(UserFactRow.name)
    )
    return [
        UserFact(name=row.name, value=row.value, updated_at=ensure_aware_utc(row.updated_at))
        for row in rows
    ]


async def current_ongoing(
    session: AsyncSession,
    *,
    user_id: int,
    open_since: datetime,
) -> OngoingEvent | None:
    row = await session.scalar(
        select(EventRow)
        .join(MessageRow, MessageRow.id == EventRow.message_id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(
            ChannelRow.user_id == user_id,
            EventRow.parent_id.is_(None),
            EventRow.started_at.is_not(None),
            EventRow.finished_at.is_(None),
            EventRow.started_at >= open_since,
        )
        .order_by(EventRow.started_at.desc())
        .limit(1)
    )
    if row is None or row.started_at is None:
        return None
    return OngoingEvent(
        id=row.id,
        tags=list(row.tags),
        started_at=ensure_aware_utc(row.started_at),
        data=dict(row.data),
        finish_label=row.finish_label or "Finish",
    )


async def finish_event(
    session: AsyncSession,
    *,
    event_id: int,
    user_id: int,
    finished_at: datetime,
) -> bool:
    owned_messages = (
        select(MessageRow.id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(ChannelRow.user_id == user_id)
        .scalar_subquery()
    )
    applied = await session.scalar(
        update(EventRow)
        .where(
            EventRow.id == event_id,
            EventRow.message_id.in_(owned_messages),
            EventRow.finished_at.is_(None),
        )
        .values(finished_at=finished_at)
        .returning(EventRow.id)
    )
    return applied is not None


def _reminder_from_row(
    row: ReminderRow, channel_type: str, channel_external_id: int | None
) -> Reminder:
    return Reminder(
        id=int(row.id),
        channel_type=channel_type,
        channel_external_id=channel_external_id,
        user_id=row.user_id,
        body=row.body,
        cron=row.cron,
        next_fire_at=ensure_aware_utc(row.next_fire_at),
        timezone=row.timezone,
    )


async def replace_reminders_for_message(
    session: AsyncSession,
    *,
    message_id: int,
    user_id: int,
    reminders: list[ReminderInput],
) -> None:
    # The surrogate key comes from the completion transaction's conditional
    # update, so the target message is guaranteed to exist.
    # Superseded interpretations retire instead of disappearing: notification
    # rows keep pointing at the cancelled reminder they were sent for.
    await session.execute(
        update(ReminderRow)
        .where(
            ReminderRow.message_id == message_id,
            ReminderRow.status == ReminderStatus.ACTIVE.value,
        )
        .values(status=ReminderStatus.CANCELLED.value)
    )
    for reminder in reminders:
        session.add(
            ReminderRow(
                message_id=message_id,
                user_id=user_id,
                body=reminder.body,
                cron=reminder.cron,
                next_fire_at=ensure_aware_utc(reminder.next_fire_at),
                timezone=reminder.timezone,
                status=ReminderStatus.ACTIVE.value,
            )
        )


async def due_reminders(session: AsyncSession, *, now: datetime, limit: int) -> list[Reminder]:
    rows = await session.execute(
        select(ReminderRow, ChannelRow.type, ChannelRow.external_id)
        .join(MessageRow, MessageRow.id == ReminderRow.message_id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(
            ReminderRow.status == ReminderStatus.ACTIVE.value,
            ReminderRow.next_fire_at <= ensure_aware_utc(now),
        )
        .order_by(ReminderRow.next_fire_at, ReminderRow.id)
        .limit(limit)
    )
    return [
        _reminder_from_row(
            row, channel_type, int(external_id) if external_id is not None else None
        )
        for row, channel_type, external_id in rows
    ]


async def advance_reminder(
    session: AsyncSession,
    *,
    reminder_id: int,
    expected_next_fire_at: datetime,
    new_next_fire_at: datetime | None,
) -> bool:
    if new_next_fire_at is None:
        values: dict[str, object] = {"status": ReminderStatus.COMPLETED.value}
    else:
        values = {"next_fire_at": ensure_aware_utc(new_next_fire_at)}
    updated = await session.scalar(
        update(ReminderRow)
        .where(
            ReminderRow.id == reminder_id,
            ReminderRow.status == ReminderStatus.ACTIVE.value,
            ReminderRow.next_fire_at == ensure_aware_utc(expected_next_fire_at),
        )
        .values(**values)
        .returning(ReminderRow.id)
    )
    return updated is not None


async def list_active_reminders(
    session: AsyncSession,
    *,
    user_id: int,
    limit: int,
) -> tuple[list[Reminder], int]:
    condition = (
        ReminderRow.user_id == user_id,
        ReminderRow.status == ReminderStatus.ACTIVE.value,
    )
    rows = await session.execute(
        select(ReminderRow, ChannelRow.type, ChannelRow.external_id)
        .join(MessageRow, MessageRow.id == ReminderRow.message_id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(*condition)
        .order_by(ReminderRow.next_fire_at, ReminderRow.id)
        .limit(limit)
    )
    total = await session.scalar(select(func.count()).select_from(ReminderRow).where(*condition))
    return [
        _reminder_from_row(
            row, channel_type, int(external_id) if external_id is not None else None
        )
        for row, channel_type, external_id in rows
    ], int(
        total or 0
    )


async def cancel_reminder(session: AsyncSession, *, reminder_id: int, user_id: int) -> bool:
    cancelled = await session.scalar(
        update(ReminderRow)
        .where(
            ReminderRow.id == reminder_id,
            ReminderRow.user_id == user_id,
            ReminderRow.status == ReminderStatus.ACTIVE.value,
        )
        .values(status=ReminderStatus.CANCELLED.value)
        .returning(ReminderRow.id)
    )
    return cancelled is not None


class SqlJournalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def upsert_inbound(self, observation: InboundObservation) -> InboundUpsertResult:
        return await upsert_inbound(self._session, observation)

    @_translates_persistence_errors
    async def next_pending(self) -> PendingMessage | None:
        return await next_pending(self._session)

    @_translates_persistence_errors
    async def apply_extraction_result(
        self,
        *,
        message_id: int,
        generation: int,
        events: list[EventInput],
        ongoing_parent_id: int | None = None,
    ) -> bool:
        return await apply_extraction_result(
            self._session,
            message_id=message_id,
            generation=generation,
            events=events,
            ongoing_parent_id=ongoing_parent_id,
        )

    @_translates_persistence_errors
    async def apply_extraction_failure(
        self,
        *,
        message_id: int,
        generation: int,
    ) -> bool:
        return await apply_extraction_failure(
            self._session,
            message_id=message_id,
            generation=generation,
        )

    @_translates_persistence_errors
    async def record_outbound(self, observation: OutboundObservation) -> None:
        await record_outbound(self._session, observation)

    @_translates_persistence_errors
    async def latest_answer_for(self, *, message_id: int) -> AnswerReference | None:
        return await latest_answer_for(self._session, message_id=message_id)

    @_translates_persistence_errors
    async def update_outbound_body(self, *, message_id: int, body: str) -> None:
        await update_outbound_body(self._session, message_id=message_id, body=body)

    @_translates_persistence_errors
    async def allocate_external_id(self) -> int:
        return await allocate_external_id(self._session)

    @_translates_persistence_errors
    async def find_owned_inbound(
        self,
        *,
        user_id: int,
        message_id: int,
    ) -> OwnedInboundMessage | None:
        return await find_owned_inbound(self._session, user_id=user_id, message_id=message_id)

    @_translates_persistence_errors
    async def delete_message_and_artifacts(self, *, message_id: int) -> None:
        await delete_message_and_artifacts(self._session, message_id=message_id)

    @_translates_persistence_errors
    async def distinct_tags_since(self, *, user_id: int, since: date) -> list[str]:
        return await distinct_tags_since(self._session, user_id=user_id, since=since)

    @_translates_persistence_errors
    async def current_ongoing(self, *, user_id: int, open_since: datetime) -> OngoingEvent | None:
        return await current_ongoing(self._session, user_id=user_id, open_since=open_since)

    @_translates_persistence_errors
    async def finish_event(self, *, event_id: int, user_id: int, finished_at: datetime) -> bool:
        return await finish_event(
            self._session,
            event_id=event_id,
            user_id=user_id,
            finished_at=finished_at,
        )


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def stored_language(self, *, user_id: int) -> str | None:
        return await self._session.scalar(
            select(UserRow.language_code).where(UserRow.id == user_id)
        )

    @_translates_persistence_errors
    async def fill_language_if_empty(self, *, user_id: int, language_code: str) -> None:
        await fill_language_if_empty(self._session, user_id=user_id, language_code=language_code)

    @_translates_persistence_errors
    async def set_language(self, *, user_id: int, language_code: str | None) -> None:
        await set_user_language(self._session, user_id=user_id, language_code=language_code)

    @_translates_persistence_errors
    async def blocked_at(self, *, user_id: int) -> datetime | None:
        value = await self._session.scalar(select(UserRow.blocked_at).where(UserRow.id == user_id))
        return ensure_aware_utc(value) if value is not None else None

    @_translates_persistence_errors
    async def set_blocked(self, *, user_id: int, blocked_at: datetime | None) -> bool:
        result = await self._session.execute(
            update(UserRow)
            .where(UserRow.id == user_id)
            .values(blocked_at=blocked_at)
            .returning(UserRow.id)
        )
        return result.scalar_one_or_none() is not None

    @_translates_persistence_errors
    async def delete_user_and_artifacts(self, *, user_id: int) -> bool:
        return await delete_user_and_artifacts(self._session, user_id=user_id)

    @_translates_persistence_errors
    async def upsert_identity(
        self,
        *,
        user_id: int,
        username: str | None,
        first_name: str | None,
        last_name: str | None,
    ) -> None:
        await upsert_user_identity(
            self._session,
            user_id=user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
        )


class SqlChannelRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def ensure(self, *, user_id: int, channel_type: str, external_id: int | None) -> int:
        return await _ensure_channel(
            self._session,
            user_id=user_id,
            channel_type=channel_type,
            external_id=external_id,
        )


class SqlMemoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def list_facts(self, *, user_id: int) -> list[UserFact]:
        return await list_facts(self._session, user_id=user_id)

    @_translates_persistence_errors
    async def upsert_facts(self, *, user_id: int, facts: list[FactInput]) -> None:
        await upsert_facts(self._session, user_id=user_id, facts=facts)


class SqlReminderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def replace_for_message(
        self,
        *,
        message_id: int,
        user_id: int,
        reminders: list[ReminderInput],
    ) -> None:
        await replace_reminders_for_message(
            self._session,
            message_id=message_id,
            user_id=user_id,
            reminders=reminders,
        )

    @_translates_persistence_errors
    async def due_reminders(self, *, now: datetime, limit: int) -> list[Reminder]:
        return await due_reminders(self._session, now=now, limit=limit)

    @_translates_persistence_errors
    async def advance(
        self,
        *,
        reminder_id: int,
        expected_next_fire_at: datetime,
        new_next_fire_at: datetime | None,
    ) -> bool:
        return await advance_reminder(
            self._session,
            reminder_id=reminder_id,
            expected_next_fire_at=expected_next_fire_at,
            new_next_fire_at=new_next_fire_at,
        )

    @_translates_persistence_errors
    async def list_active(self, *, user_id: int, limit: int) -> tuple[list[Reminder], int]:
        return await list_active_reminders(self._session, user_id=user_id, limit=limit)

    @_translates_persistence_errors
    async def cancel(self, *, reminder_id: int, user_id: int) -> bool:
        return await cancel_reminder(self._session, reminder_id=reminder_id, user_id=user_id)


class SqlReportingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def list_events(
        self,
        *,
        user_id: int,
        tag: str,
        date_from: date,
        date_to: date,
        limit: int = 10,
    ) -> tuple[list[ListedEvent], int]:
        return await list_events(
            self._session,
            user_id=user_id,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
        )

    @_translates_persistence_errors
    async def stats_events(
        self,
        *,
        user_id: int,
        tag: str,
        date_from: date,
        date_to: date,
    ) -> StatsSummary:
        return await stats_events(
            self._session,
            user_id=user_id,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
        )

    @_translates_persistence_errors
    async def list_users_with_counts(self) -> list[UserSummary]:
        return await list_users_with_counts(self._session)

    @_translates_persistence_errors
    async def user_summary(self, *, user_id: int) -> UserSummary | None:
        return await user_summary(self._session, user_id=user_id)

    @_translates_persistence_errors
    async def transcript_page(
        self,
        *,
        user_id: int,
        page: int,
        per_page: int,
    ) -> tuple[list[TranscriptEntry], int]:
        return await transcript_page(self._session, user_id=user_id, page=page, per_page=per_page)

    @_translates_persistence_errors
    async def user_exists(self, *, user_id: int) -> bool:
        return await user_exists(self._session, user_id=user_id)

    @_translates_persistence_errors
    async def transcript_batch(
        self,
        *,
        user_id: int,
        before_id: int | None,
        limit: int,
    ) -> list[TranscriptMessage]:
        return await transcript_batch(
            self._session,
            user_id=user_id,
            before_id=before_id,
            limit=limit,
        )

    @_translates_persistence_errors
    async def transcript_after(
        self,
        *,
        user_id: int,
        after_id: int,
        changed_since: datetime | None,
        limit: int,
    ) -> list[TranscriptMessage]:
        return await transcript_after(
            self._session,
            user_id=user_id,
            after_id=after_id,
            changed_since=changed_since,
            limit=limit,
        )


class SqlAdminRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def list_admins(self) -> list[AdminAccount]:
        return await list_admins(self._session)

    @_translates_persistence_errors
    async def get_admin(self, admin_id: int) -> AdminAccount | None:
        return await get_admin(self._session, admin_id)

    @_translates_persistence_errors
    async def get_admin_by_email(self, email: str) -> tuple[AdminAccount, str] | None:
        return await get_admin_by_email(self._session, email)

    @_translates_persistence_errors
    async def count_admins(self) -> int:
        return await count_admins(self._session)

    @_translates_persistence_errors
    async def create_admin(self, *, email: str, password_hash: str) -> AdminAccount | None:
        return await create_admin(self._session, email=email, password_hash=password_hash)

    @_translates_persistence_errors
    async def update_password(self, *, admin_id: int, password_hash: str) -> bool:
        return await update_admin_password(
            self._session, admin_id=admin_id, password_hash=password_hash
        )

    @_translates_persistence_errors
    async def delete_admin(self, admin_id: int) -> bool:
        return await delete_admin(self._session, admin_id)


class SqlUnitOfWork:
    """One SQLAlchemy session scoped as an atomic unit over all repositories."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.journal: JournalRepository = SqlJournalRepository(session)
        self.users: UserRepository = SqlUserRepository(session)
        self.channels: ChannelRepository = SqlChannelRepository(session)
        self.memory: MemoryRepository = SqlMemoryRepository(session)
        self.reminders: ReminderRepository = SqlReminderRepository(session)
        self.reporting: ReportingRepository = SqlReportingRepository(session)
        self.admins: AdminRepository = SqlAdminRepository(session)

    @_translates_persistence_errors
    async def commit(self) -> None:
        await self._session.commit()

    @_translates_persistence_errors
    async def rollback(self) -> None:
        await self._session.rollback()

    async def __aenter__(self) -> SqlUnitOfWork:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self._session.close()


def uow_factory(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[], SqlUnitOfWork]:
    """Build a factory of unit-of-work instances over the shared session maker."""

    def factory() -> SqlUnitOfWork:
        return SqlUnitOfWork(session_factory())

    return factory
