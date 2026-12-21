"""User identity, language preference and lifecycle persistence."""

from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from comraide.core.domain.dates import ensure_aware_utc
from comraide.storage.models import (
    ChannelRow,
    MessageRow,
    UserFactRow,
    UserRow,
)
from comraide.storage.repositories._shared import _translates_persistence_errors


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
