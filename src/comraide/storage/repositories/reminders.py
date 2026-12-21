"""Reminder schedule persistence."""

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from comraide.core.domain.dates import ensure_aware_utc
from comraide.core.domain.reminders import Reminder, ReminderInput, ReminderStatus
from comraide.storage.models import (
    ChannelRow,
    MessageRow,
    ReminderRow,
)
from comraide.storage.repositories._shared import _translates_persistence_errors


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
