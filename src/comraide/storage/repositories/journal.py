"""Journal aggregate persistence: intake upserts, extraction completion, delivery.

The module-level functions carry the intricate intake and concurrency logic;
thin repository classes adapt them to the domain port protocols.
"""

from datetime import UTC, date, datetime

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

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
    OwnedMessageRef,
    PendingMessage,
    RetryOutcome,
    command_name,
)
from comraide.core.domain.reminders import ReminderStatus
from comraide.core.shared.i18n import normalize_language_code
from comraide.storage.models import (
    ChannelRow,
    EventRow,
    MessageRow,
    ReminderRow,
    UserRow,
)
from comraide.storage.repositories._shared import _translates_persistence_errors


async def _ensure_user(
    session: AsyncSession,
    *,
    user_id: int,
    language_code: str | None,
    update_language: bool,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> str | None:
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
    # The upsert returns the stored language in the same round trip, saving a
    # follow-up select on the hottest write path. Both the insert and the
    # conflict-update paths return the row; the do-nothing conflict path
    # returns None, which is fine because record_outbound never reads it.
    return await session.scalar(statement.returning(UserRow.language_code))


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


def _is_exact_retry(body: str) -> bool:
    parts = body.strip().split()
    if len(parts) != 1:
        return False
    name = command_name(parts[0])
    return name == "retry"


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
    stored_language = await _ensure_user(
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


async def find_owned_message(
    session: AsyncSession,
    *,
    user_id: int,
    message_id: int,
) -> OwnedMessageRef | None:
    """One transcript row of any direction owned by the user, or None otherwise."""
    row = (
        await session.execute(
            select(MessageRow.id, MessageRow.direction, MessageRow.in_reply_to_id)
            .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
            .where(MessageRow.id == message_id, ChannelRow.user_id == user_id)
        )
    ).first()
    if row is None:
        return None
    return OwnedMessageRef(
        message_id=row.id,
        direction=Direction(row.direction),
        in_reply_to_id=row.in_reply_to_id,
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
            meta=observation.meta,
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
    async def find_owned_message(
        self,
        *,
        user_id: int,
        message_id: int,
    ) -> OwnedMessageRef | None:
        return await find_owned_message(self._session, user_id=user_id, message_id=message_id)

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
