"""Telegram-user inspection endpoints over the reporting read-model port."""

import math
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, status

from comraide.admin.deps import AdminDep, StateDep
from comraide.admin.schemas import (
    EventOut,
    FactOut,
    MessageOut,
    MessagePageOut,
    ReminderOut,
    TelegramUserOut,
)
from comraide.core.domain.journal import ONGOING_AUTO_FINISH_HOURS
from comraide.core.domain.reporting import StoredEvent

router = APIRouter(prefix="/api/telegram-users", tags=["telegram-users"])

MESSAGES_PER_PAGE = 20
REMINDERS_LIST_LIMIT = 100


@router.get("")
async def list_telegram_users(admin: AdminDep, state: StateDep) -> list[TelegramUserOut]:
    async with state.uow_factory() as uow:
        summaries = await uow.reporting.list_users_with_counts()
    return [
        TelegramUserOut(
            telegram_user_id=row.user_id,
            language_code=row.language_code,
            username=row.username,
            first_name=row.first_name,
            last_name=row.last_name,
            message_count=row.message_count,
            blocked_at=row.blocked_at,
        )
        for row in summaries
    ]


@router.get("/{user_id}")
async def get_telegram_user(user_id: int, admin: AdminDep, state: StateDep) -> TelegramUserOut:
    async with state.uow_factory() as uow:
        row = await uow.reporting.user_summary(user_id=user_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="telegram user not found",
        )
    return TelegramUserOut(
        telegram_user_id=row.user_id,
        language_code=row.language_code,
        username=row.username,
        first_name=row.first_name,
        last_name=row.last_name,
        message_count=row.message_count,
        blocked_at=row.blocked_at,
    )


@router.get("/{user_id}/facts")
async def list_user_facts(user_id: int, admin: AdminDep, state: StateDep) -> list[FactOut]:
    async with state.uow_factory() as uow:
        if not await uow.reporting.user_exists(user_id=user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        facts = await uow.memory.list_facts(user_id=user_id)
    return [FactOut(name=fact.name, value=fact.value, updated_at=fact.updated_at) for fact in facts]


@router.get("/{user_id}/reminders")
async def list_user_reminders(user_id: int, admin: AdminDep, state: StateDep) -> list[ReminderOut]:
    async with state.uow_factory() as uow:
        if not await uow.reporting.user_exists(user_id=user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        reminders, _total = await uow.reminders.list_active(
            user_id=user_id, limit=REMINDERS_LIST_LIMIT
        )
    return [
        ReminderOut(
            id=reminder.id,
            body=reminder.body,
            cron=reminder.cron,
            next_fire_at=reminder.next_fire_at,
            timezone=reminder.timezone,
        )
        for reminder in reminders
    ]


@router.get("/{user_id}/messages")
async def list_user_messages(
    user_id: int,
    admin: AdminDep,
    state: StateDep,
    page: int = Query(default=1, ge=1),
) -> MessagePageOut:
    async with state.uow_factory() as uow:
        if not await uow.reporting.user_exists(user_id=user_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        entries, total = await uow.reporting.transcript_page(
            user_id=user_id, page=page, per_page=MESSAGES_PER_PAGE
        )

    open_cutoff = datetime.now(UTC) - timedelta(hours=ONGOING_AUTO_FINISH_HOURS)

    def is_ongoing(event: StoredEvent) -> bool:
        return bool(
            event.started_at is not None
            and event.finished_at is None
            and event.started_at >= open_cutoff
        )

    items = [
        MessageOut(
            telegram_message_id=entry.message_external_id,
            direction=entry.direction,
            body=entry.body,
            sent_at=entry.sent_at,
            status=entry.status,
            events=[
                EventOut(
                    id=event.id,
                    parent_id=event.parent_id,
                    tags=list(event.tags),
                    event_date=event.event_date.isoformat(),
                    data=dict(event.data),
                    started_at=event.started_at,
                    finished_at=event.finished_at,
                    ongoing=is_ongoing(event),
                )
                for event in entry.events
            ],
        )
        for entry in entries
    ]
    return MessagePageOut(
        items=items,
        page=page,
        pages=max(1, math.ceil(total / MESSAGES_PER_PAGE)),
        total=total,
        per_page=MESSAGES_PER_PAGE,
    )


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_telegram_user(user_id: int, admin: AdminDep, state: StateDep) -> None:
    """Remove the user with every channel, message, event, reminder and fact.

    The deletion is one transaction: transcript rows first so events, reminders
    and answers cascade with them, then memory facts, channels and the user row.
    """
    async with state.uow_factory() as uow:
        deleted = await uow.users.delete_user_and_artifacts(user_id=user_id)
        if not deleted:
            await uow.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        await uow.commit()


@router.post("/{user_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def block_telegram_user(user_id: int, admin: AdminDep, state: StateDep) -> None:
    """Mark the user blocked: incoming messages are neither stored nor processed."""
    async with state.uow_factory() as uow:
        applied = await uow.users.set_blocked(user_id=user_id, blocked_at=datetime.now(UTC))
        if not applied:
            await uow.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        await uow.commit()


@router.post("/{user_id}/unblock", status_code=status.HTTP_204_NO_CONTENT)
async def unblock_telegram_user(user_id: int, admin: AdminDep, state: StateDep) -> None:
    """Clear the user's blocking marker; intake resumes immediately."""
    async with state.uow_factory() as uow:
        applied = await uow.users.set_blocked(user_id=user_id, blocked_at=None)
        if not applied:
            await uow.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )
        await uow.commit()
