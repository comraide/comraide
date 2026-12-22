"""Read-model queries for transcripts, statistics and user administration."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, Row, Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from comraide.core.domain.dates import ensure_aware_utc
from comraide.core.domain.journal import (
    Direction,
    MessageStatus,
)
from comraide.core.domain.reporting import (
    KeySum,
    ListedEvent,
    ReminderSource,
    StatsSummary,
    StoredEvent,
    TranscriptEntry,
    TranscriptMessage,
    UserSummary,
)
from comraide.storage.models import (
    ChannelRow,
    EventRow,
    MessageRow,
    ReminderRow,
    UserRow,
)
from comraide.storage.repositories._shared import _translates_persistence_errors

MAX_SUM_KEYS = 20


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
        # Pagination slices newest-first, so page 1 carries the most recent
        # messages and the last page the oldest; the slice itself is reversed
        # back below, keeping the on-page order oldest-to-newest.
        .order_by(MessageRow.sent_at.desc(), MessageRow.external_id.desc())
        .offset(offset)
        .limit(per_page)
    )
    messages = list(rows.scalars())
    messages.reverse()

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


SourceMessageRow = aliased(MessageRow)


def _transcript_select() -> Select[tuple[MessageRow, str, int, str]]:
    # Notification rows reference their reminder; the second join reaches the
    # message that created it, so the client can render the reply excerpt
    # without having the source loaded.
    return (
        select(MessageRow, ChannelRow.type, ReminderRow.message_id, SourceMessageRow.body)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .outerjoin(ReminderRow, ReminderRow.id == MessageRow.reminder_id)
        .outerjoin(SourceMessageRow, SourceMessageRow.id == ReminderRow.message_id)
    )


def _to_transcript_message(
    row: Row[tuple[MessageRow, str, int, str]],
) -> TranscriptMessage:
    message, channel_type, source_id, source_body = row._tuple()
    source = None
    if source_id is not None and source_body is not None:
        source = ReminderSource(id=source_id, body=source_body)
    return TranscriptMessage(
        id=message.id,
        direction=message.direction,
        body=message.body,
        sent_at=ensure_aware_utc(message.sent_at),
        status=message.status,
        channel_type=channel_type,
        in_reply_to_id=message.in_reply_to_id,
        source_changed_at=ensure_aware_utc(message.source_changed_at),
        reminder_source=source,
        meta=message.meta,
    )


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
        _transcript_select()
        .where(*conditions)
        .order_by(MessageRow.id.desc())
        .limit(limit)
    )
    return [_to_transcript_message(row) for row in rows]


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
        _transcript_select()
        .where(ChannelRow.user_id == user_id, or_(*conditions))
        .order_by(MessageRow.id)
        .limit(limit)
    )
    return [_to_transcript_message(row) for row in rows]


async def transcript_around(
    session: AsyncSession,
    *,
    user_id: int,
    message_id: int,
    radius: int,
) -> list[TranscriptMessage] | None:
    """The target row with up to radius neighbors on each side, oldest first.

    None when the target does not belong to the user's transcript, so callers
    can answer 404 rather than a misleading window of unrelated neighbors.
    """
    owned = await session.scalar(
        select(MessageRow.id)
        .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
        .where(ChannelRow.user_id == user_id, MessageRow.id == message_id)
    )
    if owned is None:
        return None
    before = await session.execute(
        _transcript_select()
        .where(ChannelRow.user_id == user_id, MessageRow.id < message_id)
        .order_by(MessageRow.id.desc())
        .limit(radius)
    )
    after = await session.execute(
        _transcript_select()
        .where(ChannelRow.user_id == user_id, MessageRow.id >= message_id)
        .order_by(MessageRow.id)
        .limit(radius + 1)
    )
    before_rows = [_to_transcript_message(row) for row in before]
    after_rows = [_to_transcript_message(row) for row in after]
    return list(reversed(before_rows)) + after_rows


async def user_exists(session: AsyncSession, *, user_id: int) -> bool:
    return await session.get(UserRow, user_id) is not None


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

    @_translates_persistence_errors
    async def transcript_around(
        self,
        *,
        user_id: int,
        message_id: int,
        radius: int,
    ) -> list[TranscriptMessage] | None:
        return await transcript_around(
            self._session,
            user_id=user_id,
            message_id=message_id,
            radius=radius,
        )
