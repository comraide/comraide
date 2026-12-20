import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.engine.url import URL
from sqlalchemy.exc import IntegrityError

from alembic import command

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://postgres@localhost:5432/comraide_test"


def _base_test_url() -> str:
    return os.environ.get("COMRAIDE_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


def _fresh_database() -> Iterator[tuple[str, URL]]:
    base_url = make_url(_base_test_url())
    database = f"comraide_migration_test_{uuid.uuid4().hex[:12]}"
    admin_url = base_url.set(database="postgres")
    migration_url = base_url.set(database=database)
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database}"'))
    try:
        yield database, migration_url
    finally:
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        admin_engine.dispose()


def _config(migration_url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", migration_url)
    return config


@pytest.fixture
def fresh_database() -> Iterator[tuple[str, str]]:
    yield from (
        (database, url.render_as_string(hide_password=False)) for database, url in _fresh_database()
    )


def test_users_migration_backfills_existing_messages_without_losing_rows(
    fresh_database: tuple[str, str],
) -> None:
    _, migration_url = fresh_database
    config = _config(migration_url)
    command.upgrade(config, "0001_messages")

    first_sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    second_sent = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    engine = create_engine(migration_url)
    try:
        with engine.begin() as connection:
            for message_id, sent_at, body in [
                (1, first_sent, "Ran 5 km"),
                (2, second_sent, "Ran 6 km"),
            ]:
                connection.execute(
                    text(
                        """\
                        INSERT INTO messages (
                            chat_id, telegram_message_id, direction, body,
                            sent_at, source_changed_at, last_update_id, timezone,
                            event_date, status, event_type, data
                        ) VALUES (
                            42, :message_id, 'inbound', :body,
                            :sent_at, :sent_at, :message_id, 'UTC',
                            DATE '2026-01-01', 'ready', 'activity', '{}'::jsonb
                        )
                        """
                    ),
                    {"message_id": message_id, "sent_at": sent_at, "body": body},
                )
    finally:
        engine.dispose()

    command.upgrade(config, "0003_user_language")

    engine = create_engine(migration_url)
    try:
        with engine.connect() as connection:
            user_row = connection.execute(
                text("SELECT telegram_user_id, language_code FROM users")
            ).one()
            assert user_row.telegram_user_id == 42
            assert user_row.language_code is None

            message_rows = connection.execute(
                text(
                    """\
                    SELECT telegram_message_id, user_id
                    FROM messages
                    ORDER BY telegram_message_id
                    """
                )
            ).all()
            assert [(row.telegram_message_id, row.user_id) for row in message_rows] == [
                (1, 42),
                (2, 42),
            ]

            with (
                pytest.raises(IntegrityError),
                engine.begin() as failing_connection,
            ):
                failing_connection.execute(
                    text(
                        """\
                        INSERT INTO messages (
                            chat_id, telegram_message_id, direction, body,
                            sent_at, source_changed_at, last_update_id, timezone,
                            event_date, status, event_type, data, generation, user_id
                        ) VALUES (
                            999, 1, 'inbound', 'orphan',
                            NOW(), NOW(), 1, 'UTC',
                            NULL, 'ignored', NULL, '{}'::jsonb, 0, 999
                        )
                        """
                    )
                )
    finally:
        engine.dispose()


def test_events_migration_creates_hierarchical_schema_after_dev_wipe(
    fresh_database: tuple[str, str],
) -> None:
    _, migration_url = fresh_database
    config = _config(migration_url)
    command.upgrade(config, "0003_user_language")

    engine = create_engine(migration_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """\
                    INSERT INTO users (telegram_user_id, language_code)
                    VALUES (42, 'en')
                    """
                )
            )
            connection.execute(
                text(
                    """\
                    INSERT INTO messages (
                        chat_id, telegram_message_id, user_id, direction, body,
                        sent_at, source_changed_at, last_update_id, timezone,
                        event_date, status, event_type, data, generation
                    ) VALUES (
                        42, 1, 42, 'inbound', 'legacy row to be wiped',
                        NOW(), NOW(), 1, 'UTC',
                        DATE '2026-01-01', 'ready', 'activity', '{}'::jsonb, 1
                    )
                    """
                )
            )
    finally:
        engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(migration_url)
    try:
        with engine.begin() as connection:
            remaining = connection.execute(text("SELECT count(*) FROM messages")).scalar()
            assert remaining == 0, "dev-stage migration must wipe legacy rows before reshape"

            columns = {
                row.column_name
                for row in connection.execute(
                    text(
                        """\
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_name = 'messages'
                        """
                    )
                )
            }
            assert "event_type" not in columns
            assert "event_date" not in columns
            assert "data" not in columns

            channel_id = connection.execute(
                text("SELECT id FROM channels WHERE user_id = 42 AND type = 'telegram'")
            ).scalar_one()
            message_id = connection.execute(
                text(
                    """\
                    INSERT INTO messages (
                        channel_id, telegram_message_id, direction, body,
                        sent_at, source_changed_at, last_update_id, timezone,
                        status, generation
                    ) VALUES (
                        :channel_id, 1, 'inbound', 'I made a workout',
                        NOW(), NOW(), 1, 'UTC', 'ready', 1
                    )
                    RETURNING id
                    """
                ),
                {"channel_id": channel_id},
            ).scalar_one()
            parent_id = connection.execute(
                text(
                    """\
                    INSERT INTO events (
                        message_id, parent_id, tags, event_date, data
                    ) VALUES (
                        :message_id, NULL, ARRAY['workout'], DATE '2026-01-01', '{}'::jsonb
                    )
                    RETURNING id
                    """
                ),
                {"message_id": message_id},
            ).scalar()
            connection.execute(
                text(
                    """\
                    INSERT INTO events (
                        message_id, parent_id, tags, event_date, data
                    ) VALUES (
                        :message_id, :parent_id, ARRAY['workout','squats'],
                        DATE '2026-01-01', '{"reps": 8}'::jsonb
                    )
                    """
                ),
                {"parent_id": parent_id, "message_id": message_id},
            )

            with (
                pytest.raises(IntegrityError),
                engine.begin() as failing_connection,
            ):
                failing_connection.execute(
                    text(
                        """\
                        INSERT INTO events (
                            message_id, parent_id, tags, event_date, data
                        ) VALUES (
                            1, NULL, ARRAY[]::text[], DATE '2026-01-01', '{}'::jsonb
                        )
                        """
                    )
                )

            with (
                pytest.raises(IntegrityError),
                engine.begin() as orphan_connection,
            ):
                orphan_connection.execute(
                    text(
                        """\
                        INSERT INTO events (
                            message_id, parent_id, tags, event_date, data
                        ) VALUES (
                            999, NULL, ARRAY['x'], DATE '2026-01-01', '{}'::jsonb
                        )
                        """
                    )
                )

            count = connection.execute(text("SELECT count(*) FROM events")).scalar()
            assert count == 2
            connection.execute(text("DELETE FROM messages WHERE id = :mid"), {"mid": message_id})
            count = connection.execute(text("SELECT count(*) FROM events")).scalar()
            assert count == 0, "deleting the message must cascade to its events"
    finally:
        engine.dispose()
