"""Translation of raw aiogram updates into domain intake observations."""

from datetime import UTC, datetime

from aiogram.enums import ChatType
from aiogram.types import Update

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import CallbackObservation, InboundObservation


def _message_datetime(value: int | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(value, UTC)


def observation_from_update(
    update: Update,
    *,
    allowed_user_ids: frozenset[int],
    timezone: str,
) -> InboundObservation | None:
    message = update.edited_message if update.edited_message is not None else update.message
    if message is None or message.text is None:
        return None
    if message.from_user is None:
        return None
    if allowed_user_ids and message.from_user.id not in allowed_user_ids:
        return None
    if message.chat.type != ChatType.PRIVATE:
        return None
    message_date = _message_datetime(message.date)
    source_changed_at = (
        _message_datetime(message.edit_date) if message.edit_date is not None else message_date
    )
    reply_to_message_id = None
    if message.reply_to_message is not None:
        reply_to_message_id = message.reply_to_message.message_id
    return InboundObservation(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=message.chat.id,
        user_external_id=message.from_user.id,
        message_external_id=message.message_id,
        body=message.text,
        sent_at=message_date,
        source_changed_at=source_changed_at,
        delivery_sequence=update.update_id,
        timezone=timezone,
        language_code=message.from_user.language_code,
        reply_to_external_id=reply_to_message_id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
        last_name=message.from_user.last_name,
    )


def callback_from_update(
    update: Update,
    *,
    allowed_user_ids: frozenset[int],
) -> CallbackObservation | None:
    query = update.callback_query
    if query is None or query.data is None or query.message is None:
        return None
    if query.from_user is None:
        return None
    if allowed_user_ids and query.from_user.id not in allowed_user_ids:
        return None
    if query.message.chat.type != ChatType.PRIVATE:
        return None
    message_text = getattr(query.message, "text", None) or ""
    return CallbackObservation(
        interaction_id=query.id,
        user_id=query.from_user.id,
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=query.message.chat.id,
        message_external_id=query.message.message_id,
        message_text=message_text,
        data=query.data,
        user_language_code=query.from_user.language_code,
    )
