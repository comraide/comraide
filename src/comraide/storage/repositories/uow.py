"""The unit of work composing all repository adapters over one session."""

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from comraide.core.domain.ports import (
    AdminRepository,
    ChannelRepository,
    JournalRepository,
    MemoryRepository,
    ReminderRepository,
    ReportingRepository,
    UserRepository,
)
from comraide.storage.repositories._shared import _translates_persistence_errors
from comraide.storage.repositories.admins import SqlAdminRepository
from comraide.storage.repositories.journal import SqlChannelRepository, SqlJournalRepository
from comraide.storage.repositories.memory import SqlMemoryRepository
from comraide.storage.repositories.reminders import SqlReminderRepository
from comraide.storage.repositories.reporting import SqlReportingRepository
from comraide.storage.repositories.users import SqlUserRepository


class SqlUnitOfWork:
    """One SQLAlchemy session scoped as an atomic unit over all repositories."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self.journal: JournalRepository = SqlJournalRepository(session)
        self.users: UserRepository = SqlUserRepository(session)
        self.channels: ChannelRepository = SqlChannelRepository(session)
        self.memory: MemoryRepository = SqlMemoryRepository(session)
        self.reminders: ReminderRepository = SqlReminderRepository(session)
        self.reporting: ReportingRepository = SqlReportingRepository(session)
        self.admins: AdminRepository = SqlAdminRepository(session)

    @_translates_persistence_errors
    async def commit(self) -> None:
        await self._session.commit()

    @_translates_persistence_errors
    async def rollback(self) -> None:
        await self._session.rollback()

    async def __aenter__(self) -> SqlUnitOfWork:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self._session.close()


def uow_factory(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[], SqlUnitOfWork]:
    """Build a factory of unit-of-work instances over the shared session maker."""

    def factory() -> SqlUnitOfWork:
        return SqlUnitOfWork(session_factory())

    return factory
