import math

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, tuple_
from sqlalchemy.sql.expression import select

from journal_bot.persistence import EventRow, MessageRow, UserRow
from journal_bot.web.deps import AdminDep, StateDep
from journal_bot.web.schemas import EventOut, MessageOut, MessagePageOut, TelegramUserOut

router = APIRouter(prefix="/api/telegram-users", tags=["telegram-users"])

MESSAGES_PER_PAGE = 20


@router.get("")
async def list_telegram_users(admin: AdminDep, state: StateDep) -> list[TelegramUserOut]:
    message_count = (
        select(func.count())
        .select_from(MessageRow)
        .where(MessageRow.user_id == UserRow.telegram_user_id)
        .correlate(UserRow)
        .scalar_subquery()
    )
    async with state.session_factory() as session:
        rows = await session.execute(
            select(
                UserRow.telegram_user_id,
                UserRow.language_code,
                message_count.label("message_count"),
            ).order_by(UserRow.telegram_user_id)
        )
        return [
            TelegramUserOut(
                telegram_user_id=row.telegram_user_id,
                language_code=row.language_code,
                message_count=row.message_count,
            )
            for row in rows
        ]


@router.get("/{user_id}/messages")
async def list_user_messages(
    user_id: int,
    admin: AdminDep,
    state: StateDep,
    page: int = Query(default=1, ge=1),
) -> MessagePageOut:
    async with state.session_factory() as session:
        user = await session.get(UserRow, user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="telegram user not found",
            )

        total_row = await session.execute(
            select(func.count()).select_from(MessageRow).where(MessageRow.user_id == user_id)
        )
        total = total_row.scalar_one()
        pages = max(1, math.ceil(total / MESSAGES_PER_PAGE))
        offset = (page - 1) * MESSAGES_PER_PAGE

        rows = await session.execute(
            select(MessageRow)
            .where(MessageRow.user_id == user_id)
            .order_by(MessageRow.sent_at, MessageRow.telegram_message_id)
            .offset(offset)
            .limit(MESSAGES_PER_PAGE)
        )
        messages = list(rows.scalars())

        events_by_key: dict[tuple[int, int], list[EventRow]] = {}
        if messages:
            keys = [(message.chat_id, message.telegram_message_id) for message in messages]
            event_rows = await session.execute(
                select(EventRow)
                .where(tuple_(EventRow.chat_id, EventRow.telegram_message_id).in_(keys))
                .order_by(EventRow.id)
            )
            for event in event_rows.scalars():
                events_by_key.setdefault((event.chat_id, event.telegram_message_id), []).append(
                    event
                )

        items = [
            MessageOut(
                telegram_message_id=message.telegram_message_id,
                direction=message.direction,
                body=message.body,
                sent_at=message.sent_at,
                status=message.status,
                events=[
                    EventOut(
                        id=event.id,
                        parent_id=event.parent_id,
                        tags=list(event.tags),
                        event_date=event.event_date.isoformat(),
                        data=dict(event.data),
                    )
                    for event in events_by_key.get(
                        (message.chat_id, message.telegram_message_id), []
                    )
                ],
            )
            for message in messages
        ]
        return MessagePageOut(
            items=items,
            page=page,
            pages=pages,
            total=total,
            per_page=MESSAGES_PER_PAGE,
        )
