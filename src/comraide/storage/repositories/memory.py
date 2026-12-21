"""Long-term memory fact persistence."""

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from comraide.core.domain.dates import ensure_aware_utc
from comraide.core.domain.memory import FactInput, UserFact
from comraide.storage.models import UserFactRow
from comraide.storage.repositories._shared import _translates_persistence_errors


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


class SqlMemoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @_translates_persistence_errors
    async def list_facts(self, *, user_id: int) -> list[UserFact]:
        return await list_facts(self._session, user_id=user_id)

    @_translates_persistence_errors
    async def upsert_facts(self, *, user_id: int, facts: list[FactInput]) -> None:
        await upsert_facts(self._session, user_id=user_id, facts=facts)
