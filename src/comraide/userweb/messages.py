"""Transcript endpoints of the user-facing journal interface."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import InboundObservation
from comraide.core.domain.reporting import TranscriptMessage
from comraide.core.shared.i18n import catalog_text, normalize_language_code
from comraide.core.shared.richtext import render_reminder_notification
from comraide.userweb.deps import StateDep, UserDep
from comraide.userweb.schemas import MessageIn, ReminderSourceOut, TranscriptMessageOut

router = APIRouter(prefix="/api/messages", tags=["user-messages"])

TRANSCRIPT_BATCH_SIZE = 30


def _rendered_html(row: TranscriptMessage, *, locale: str) -> str | None:
    # Rich rendering is driven by the row metadata alone: it is self-sufficient
    # even after the reminder reference is nulled with the source's deletion.
    # The title renders in the interface locale at serve time, so it follows a
    # language change without rewriting stored rows.
    if row.meta is None:
        return None
    content = row.meta.get("content")
    if not isinstance(content, str):
        return None
    return render_reminder_notification(
        title=catalog_text(locale, "reminder.title"),
        content=content,
    )


def _transcript_out(row: TranscriptMessage, *, locale: str) -> TranscriptMessageOut:
    if row.source_changed_at is None:
        raise ValueError("transcript rows must carry the source watermark")
    source = row.reminder_source
    return TranscriptMessageOut(
        id=row.id,
        direction=row.direction,
        body=row.body,
        sent_at=row.sent_at,
        channel_type=row.channel_type,
        status=row.status,
        in_reply_to_id=row.in_reply_to_id,
        source_changed_at=row.source_changed_at,
        reminder_source=(
            ReminderSourceOut(id=source.id, body=source.body) if source is not None else None
        ),
        html=_rendered_html(row, locale=locale),
        event_parent_message_id=row.event_parent_message_id,
        event_child_message_ids=list(row.event_child_message_ids),
    )


@router.get("")
async def list_messages(
    user_id: UserDep,
    state: StateDep,
    before_id: int | None = Query(default=None),
    after_id: int | None = Query(default=None),
    changed_since: Annotated[datetime | None, Query()] = None,
) -> list[TranscriptMessageOut]:
    # before_id pages backwards through history (newest first); after_id polls
    # forward for rows newer than the cursor (oldest first) so a live client
    # picks up system answers and activity from other channels. changed_since
    # carries the client's newest seen source watermark so rows rewritten in
    # place (edited messages, updated answers) re-appear and are merged.
    async with state.uow_factory() as uow:
        if after_id is not None:
            rows = await uow.reporting.transcript_after(
                user_id=user_id,
                after_id=after_id,
                changed_since=changed_since,
                limit=TRANSCRIPT_BATCH_SIZE,
            )
        else:
            rows = await uow.reporting.transcript_batch(
                user_id=user_id,
                before_id=before_id,
                limit=TRANSCRIPT_BATCH_SIZE,
            )
        stored = await uow.users.stored_language(user_id=user_id)
    locale = normalize_language_code(stored)
    return [_transcript_out(row, locale=locale) for row in rows]


AROUND_RADIUS = 10


@router.get("/around/{message_id}")
async def messages_around(
    user_id: UserDep,
    state: StateDep,
    message_id: int,
) -> list[TranscriptMessageOut]:
    """A window of transcript rows centered on one message, oldest first.

    Backs the reply-reference jump in the interface: when the source message
    sits outside the loaded window, the client loads it with ten neighbors on
    each side and splices the island into the transcript chronologically.
    """
    async with state.uow_factory() as uow:
        rows = await uow.reporting.transcript_around(
            user_id=user_id,
            message_id=message_id,
            radius=AROUND_RADIUS,
        )
        stored = await uow.users.stored_language(user_id=user_id)
    if rows is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="message not found")
    locale = normalize_language_code(stored)
    return [_transcript_out(row, locale=locale) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def send_message(
    user_id: UserDep,
    state: StateDep,
    payload: MessageIn,
) -> TranscriptMessageOut:
    """Journal one web-composed message through the same intake as Telegram.

    The request commits the row and returns immediately; extraction runs in the
    bot process, which drains the pending backlog on a fixed cadence.
    """
    async with state.uow_factory() as uow:
        external_id = await uow.journal.allocate_external_id()
    now = datetime.now(UTC)
    result = await state.journal.handle_inbound(
        InboundObservation(
            channel_type=ChannelType.WEB,
            channel_external_id=None,
            user_external_id=user_id,
            message_external_id=external_id,
            body=payload.body,
            sent_at=now,
            source_changed_at=now,
            delivery_sequence=None,
            timezone=state.timezone,
            language_code=None,
            reply_to_external_id=None,
            username=None,
            first_name=None,
            last_name=None,
        ),
        edited=False,
        drain=False,
    )
    if result is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account is blocked")
    return TranscriptMessageOut(
        id=result.message_id,
        direction="inbound",
        body=payload.body,
        sent_at=now,
        channel_type=ChannelType.WEB.value,
        # Commands journal as ignored; free text waits for extraction.
        status="ignored" if result.is_command else "pending",
        in_reply_to_id=None,
        source_changed_at=now,
    )


@router.put("/{message_id}")
async def edit_message(
    user_id: UserDep,
    state: StateDep,
    message_id: int,
    payload: MessageIn,
) -> TranscriptMessageOut:
    """Revise one own inbound message exactly like a Telegram edit.

    The original send instant and timezone are preserved; the newer source
    timestamp makes the revision win the upsert arbitration, which requeues
    extraction whenever the text actually changed.
    """
    async with state.uow_factory() as uow:
        owned = await uow.journal.find_owned_inbound(user_id=user_id, message_id=message_id)
    if owned is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="message not found")
    now = datetime.now(UTC)
    result = await state.journal.handle_inbound(
        InboundObservation(
            channel_type=owned.channel_type,
            channel_external_id=owned.channel_external_id,
            user_external_id=user_id,
            message_external_id=owned.message_external_id,
            body=payload.body,
            sent_at=owned.sent_at,
            source_changed_at=now,
            delivery_sequence=None,
            timezone=owned.timezone,
            language_code=None,
            reply_to_external_id=None,
            username=None,
            first_name=None,
            last_name=None,
        ),
        edited=True,
        drain=False,
    )
    if result is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account is blocked")
    # An unchanged edit advances only the source watermark: the row keeps its
    # prior status; a changed one requeues exactly like a fresh observation.
    row_status = owned.status
    if result.content_changed:
        row_status = "ignored" if result.is_command else "pending"
    return TranscriptMessageOut(
        id=owned.message_id,
        direction="inbound",
        body=payload.body,
        sent_at=owned.sent_at,
        channel_type=owned.channel_type.value,
        status=row_status,
        in_reply_to_id=None,
        source_changed_at=now,
    )


@router.delete("/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(
    user_id: UserDep,
    state: StateDep,
    message_id: int,
) -> Response:
    """Remove one own message with everything its existence produced.

    Inbound rows cascade to their events, reminders, notifications and the
    system's replies, and a completion in flight discards itself through the
    conditional write. Independent outbound rows such as reminder notifications
    delete on their own; answer rows are collected with their source instead.
    """
    deleted = await state.journal.delete_own_message(user_id=user_id, message_id=message_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="message not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
