"""Admin account persistence."""

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from comraide.core.domain.reporting import AdminAccount
from comraide.storage.models import AdminRow
from comraide.storage.repositories._shared import _translates_persistence_errors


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
