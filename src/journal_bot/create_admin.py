"""CLI: create an admin account for the web interface.

Usage: python -m journal_bot.create_admin <email> [--password <password>]

Without --password the password is read interactively with hidden input.
"""

import argparse
import asyncio
import getpass
import sys

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.admin_security import hash_password
from journal_bot.config import get_settings
from journal_bot.persistence import (
    AdminRow,
    create_engine_for_url,
    create_session_factory,
)

MIN_ADMIN_PASSWORD_LENGTH = 12


async def create_admin_account(
    email: str,
    password: str,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    engine = None
    if session_factory is None:
        settings = get_settings()
        engine = create_engine_for_url(settings.database_url, pool_size=1)
        session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            admin = AdminRow(email=email, password_hash=hash_password(password))
            session.add(admin)
            await session.commit()
            await session.refresh(admin)
            return admin.id
    finally:
        if engine is not None:
            await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a web admin account.")
    parser.add_argument("email", help="admin email address")
    parser.add_argument(
        "--password",
        help="admin password; omit for an interactive hidden prompt",
        default=None,
    )
    args = parser.parse_args()
    email = args.email.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        print("error: invalid email address", file=sys.stderr)
        return 2

    password = args.password
    if password is None:
        password = getpass.getpass("Password: ")
        repeated = getpass.getpass("Repeat password: ")
        if password != repeated:
            print("error: passwords do not match", file=sys.stderr)
            return 2
    if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        print(
            f"error: password must be at least {MIN_ADMIN_PASSWORD_LENGTH} characters",
            file=sys.stderr,
        )
        return 2

    try:
        admin_id = asyncio.run(create_admin_account(email, password))
    except IntegrityError:
        print(f"error: admin with email {email} already exists", file=sys.stderr)
        return 1
    print(f"created admin {email} with id {admin_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
