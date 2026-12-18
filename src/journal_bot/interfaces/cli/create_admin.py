"""CLI: create an admin account for the web interface.

Usage: python -m journal_bot.interfaces.cli.create_admin <email> [--password <password>]

Without --password the password is read interactively with hidden input.
"""

import argparse
import asyncio
import getpass
import sys

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.domain.admins import MIN_ADMIN_PASSWORD_LENGTH
from journal_bot.infrastructure.persistence.database import (
    create_engine_for_url,
    create_session_factory,
)
from journal_bot.infrastructure.persistence.repositories import uow_factory
from journal_bot.infrastructure.security import hash_password
from journal_bot.shared.config import get_settings


async def create_admin_account(
    email: str,
    password: str,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int | None:
    engine = None
    if session_factory is None:
        settings = get_settings()
        engine = create_engine_for_url(settings.database_url, pool_size=1)
        session_factory = create_session_factory(engine)
    try:
        make_uow = uow_factory(session_factory)
        async with make_uow() as uow:
            admin = await uow.admins.create_admin(
                email=email, password_hash=hash_password(password)
            )
            if admin is None:
                return None
            await uow.commit()
            admin_id: int = admin.id
            return admin_id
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

    admin_id = asyncio.run(create_admin_account(email, password))
    if admin_id is None:
        print(f"error: admin with email {email} already exists", file=sys.stderr)
        return 1
    print(f"created admin {email} with id {admin_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
