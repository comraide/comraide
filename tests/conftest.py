import os
import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from alembic import command
from comraide.admin.config import AdminSettings
from comraide.storage.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.storage.models import (
    EventRow,
    MessageRow,
    ReminderRow,
    UserFactRow,
    UserRow,
)
from comraide.telegram.config import BotSettings
from comraide.telegram.polling import build_application
from comraide.userweb.config import UserwebSettings
from tests.helpers import CHAT_ID, TEST_TIMEZONE, USER_ID, FakeSender, ScriptedExtractor

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://postgres@localhost:5432/comraide_test"


def _test_url() -> str:
    return os.environ.get("COMRAIDE_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


def _assert_safe_test_database(database_url: str) -> None:
    parsed = make_url(database_url)
    database = parsed.database or ""
    if "test" not in database.lower():
        raise RuntimeError("integration tests require a dedicated database with 'test' in its name")
    application_url = os.environ.get("DATABASE_URL")
    if application_url and make_url(application_url).database == database:
        raise RuntimeError("integration tests must not use DATABASE_URL of the application")


def _create_database_if_missing(database_url: str) -> None:
    parsed = make_url(database_url)
    database = parsed.database or ""
    if re.fullmatch(r"[A-Za-z0-9_]+", database) is None:
        raise RuntimeError("test database name must be a simple identifier")
    admin_url = parsed.set(database="postgres")
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", echo=False)
    try:
        with engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :database"),
                {"database": database},
            ).scalar()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{database}"'))
    finally:
        engine.dispose()


def _migrate(database_url: str) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
def test_database_url() -> str:
    database_url = _test_url()
    _assert_safe_test_database(database_url)
    _create_database_if_missing(database_url)
    _migrate(database_url)
    return database_url


@pytest_asyncio.fixture
async def session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine_for_url(test_database_url, pool_size=4)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE messages, users, admins CASCADE"))
    factory = create_session_factory(engine)
    yield factory
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE messages, users, admins CASCADE"))
    await engine.dispose()


@pytest.fixture
def settings() -> BotSettings:
    return BotSettings(
        telegram_bot_token="test-token",
        allowed_user_ids=frozenset({USER_ID}),
        database_url="postgresql+psycopg://postgres@localhost:5432/comraide_test",
        timezone=TEST_TIMEZONE,
        openai_base_url="http://model.invalid/v1",
        openai_api_key="test-key",
        openai_model="test-model",
        extraction_max_retries=1,
        extraction_backoff_seconds=0,
        max_reply_chars=3500,
    )


@pytest.fixture
def admin_settings() -> AdminSettings:
    return AdminSettings(
        database_url="postgresql+psycopg://postgres@localhost:5432/comraide_test",
    )


@pytest.fixture
def userweb_settings() -> UserwebSettings:
    return UserwebSettings(
        database_url="postgresql+psycopg://postgres@localhost:5432/comraide_test",
        telegram_bot_token="test-token",
        telegram_oidc_client_secret="test-oidc-secret",
        allowed_user_ids=frozenset({USER_ID}),
        timezone=TEST_TIMEZONE,
    )


@pytest.fixture
def extractor() -> ScriptedExtractor:
    return ScriptedExtractor()


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def application(
    settings: BotSettings,
    session_factory: async_sessionmaker[AsyncSession],
    sender: FakeSender,
    extractor: ScriptedExtractor,
):
    return build_application(
        settings=settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )


async def fetch_messages(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[MessageRow]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(MessageRow).order_by(MessageRow.external_id, MessageRow.direction)
        )
        return list(rows.all())


async def fetch_events(session_factory: async_sessionmaker[AsyncSession]) -> list[EventRow]:
    async with session_factory() as session:
        rows = await session.scalars(select(EventRow).order_by(EventRow.id))
        return list(rows.all())


async def fetch_users(session_factory: async_sessionmaker[AsyncSession]) -> list[UserRow]:
    async with session_factory() as session:
        rows = await session.scalars(select(UserRow).order_by(UserRow.id))
        return list(rows.all())


async def fetch_facts(session_factory: async_sessionmaker[AsyncSession]) -> list[UserFactRow]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(UserFactRow).order_by(UserFactRow.user_id, UserFactRow.name)
        )
        return list(rows.all())


async def fetch_reminders(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[ReminderRow]:
    async with session_factory() as session:
        rows = await session.scalars(select(ReminderRow).order_by(ReminderRow.id))
        return list(rows.all())


async def inbound_rows(session_factory: async_sessionmaker[AsyncSession]) -> list[MessageRow]:
    return [row for row in await fetch_messages(session_factory) if row.direction == "inbound"]


async def outbound_rows(session_factory: async_sessionmaker[AsyncSession]) -> list[MessageRow]:
    return [row for row in await fetch_messages(session_factory) if row.direction == "outbound"]


__all__ = ["CHAT_ID", "fetch_messages", "fetch_users", "inbound_rows", "outbound_rows"]
