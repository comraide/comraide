import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from alembic import command

ROOT                      = Path(__file__).resolve().parents[2]
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://postgres@localhost:5432/journal_bot_test"


def _base_test_url() -> str:
    return os.environ.get("JOURNAL_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)


def test_users_migration_backfills_existing_messages_without_losing_rows() -> None:
    base_url      = make_url(_base_test_url())
    database      = f"journal_bot_migration_test_{uuid.uuid4().hex[:12]}"
    admin_url     = base_url.set(database="postgres")
    migration_url = base_url.set(database=database).render_as_string(hide_password=False)
    admin_engine  = create_engine(admin_url, isolation_level="AUTOCOMMIT")

    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database}"'))

    try:
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", migration_url)
        command.upgrade(config, "0001_messages")

        first_sent  = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        second_sent = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
        engine      = create_engine(migration_url)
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
                connection.execute(
                    text(
                        """\
                        INSERT INTO messages (
                            chat_id, telegram_message_id, direction, body,
                            sent_at, source_changed_at, last_update_id, timezone,
                            event_date, status, event_type, data
                        ) VALUES (
                            42, 10001, 'outbound', 'Saved',
                            TIMESTAMP WITH TIME ZONE '2026-01-01 12:30:00+00',
                            TIMESTAMP WITH TIME ZONE '2026-01-01 12:30:00+00',
                            NULL, 'UTC', NULL, 'ignored', NULL, '{}'::jsonb
                        )
                        """
                    )
                )
        finally:
            engine.dispose()

        command.upgrade(config, "head")

        engine = create_engine(migration_url)
        try:
            with engine.connect() as connection:
                user_row = connection.execute(
                    text(
                        """\
                        SELECT telegram_user_id, language_code
                        FROM users
                        """
                    )
                ).one()
                assert user_row.telegram_user_id == 42
                assert user_row.language_code is None

                message_rows = connection.execute(
                    text(
                        """\
                        SELECT telegram_message_id, user_id, body
                        FROM messages
                        ORDER BY telegram_message_id
                        """
                    )
                ).all()
                assert [(row.telegram_message_id, row.user_id) for row in message_rows] == [
                    (1, 42),
                    (2, 42),
                    (10001, 42),
                ]
                assert [row.body for row in message_rows] == ["Ran 5 km", "Ran 6 km", "Saved"]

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
    finally:
        with admin_engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
        admin_engine.dispose()
