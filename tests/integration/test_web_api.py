from datetime import UTC, date, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.expression import select
from starlette.testclient import TestClient

import comraide.cli.create_admin as cli
from comraide.admin.app import create_app
from comraide.core.shared.security import hash_password, verify_password
from comraide.storage.models import (
    AdminRow,
    ChannelRow,
    EventRow,
    MessageRow,
    ReminderRow,
    UserFactRow,
    UserRow,
)

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "correct-horse-battery"


@pytest.fixture
def client(
    session_factory: async_sessionmaker[AsyncSession],
    admin_settings,
) -> TestClient:
    app = create_app(
        settings=admin_settings,
        session_factory=session_factory,
        session_secret="test-secret",
    )
    with TestClient(app) as test_client:
        yield test_client


async def seed_admin(
    session_factory: async_sessionmaker[AsyncSession],
    email: str = ADMIN_EMAIL,
    password: str = ADMIN_PASSWORD,
) -> int:
    async with session_factory() as session:
        admin = AdminRow(email=email, password_hash=hash_password(password))
        session.add(admin)
        await session.commit()
        await session.refresh(admin)
        return admin.id


def login(client: TestClient, email: str = ADMIN_EMAIL, password: str = ADMIN_PASSWORD) -> None:
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text


async def seed_user_with_messages(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int = 42,
    message_count: int = 0,
    with_events: bool = False,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> None:
    async with session_factory() as session:
        session.add(
            UserRow(
                id=user_id,
                language_code="en",
                username=username,
                first_name=first_name,
                last_name=last_name,
            )
        )
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="telegram", external_id=user_id)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        message_ids: list[int] = []
        for index in range(1, message_count + 1):
            message = MessageRow(
                channel_id=channel.id,
                external_id=index,
                direction="inbound",
                body=f"message number {index}",
                sent_at=sent.replace(minute=index % 60, hour=12 + index // 60),
                source_changed_at=sent,
                last_update_id=index,
                timezone="UTC",
                status="ready",
                generation=1,
            )
            session.add(message)
            await session.flush()
            message_ids.append(message.id)
        if with_events and message_count >= 1:
            parent = EventRow(
                message_id=message_ids[0],
                parent_id=None,
                tags=["workout"],
                event_date=date(2026, 1, 1),
                data={},
            )
            session.add(parent)
            await session.flush()
            session.add(
                EventRow(
                    message_id=message_ids[0],
                    parent_id=parent.id,
                    tags=["workout", "squats"],
                    event_date=date(2026, 1, 1),
                    data={"exercise": "squats", "reps": 8},
                )
            )
        await session.commit()


async def test_login_logout_and_me_flow(client, session_factory) -> None:
    await seed_admin(session_factory)

    unauthenticated = client.get("/api/auth/me")
    assert unauthenticated.status_code == 401

    wrong = client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"}
    )
    assert wrong.status_code == 401

    login(client)
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == ADMIN_EMAIL
    assert "id" in me.json()

    logout = client.post("/api/auth/logout")
    assert logout.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


async def test_login_verifies_password_even_for_unknown_email(
    client, session_factory, monkeypatch
) -> None:
    """Skipping verification for unknown emails answers measurably faster and
    enumerates valid admin accounts; the verify call must run either way."""
    await seed_admin(session_factory)
    calls = []
    real_verify = verify_password

    def spy(password_hash: str, password: str) -> bool:
        calls.append(password)
        return real_verify(password_hash, password)

    monkeypatch.setattr("comraide.admin.auth.verify_password", spy)

    unknown = client.post(
        "/api/auth/login", json={"email": "ghost@example.com", "password": "any-password-1"}
    )
    assert unknown.status_code == 401
    assert len(calls) == 1, "verification must run even when the email is unknown"

    wrong = client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"}
    )
    assert wrong.status_code == 401
    assert len(calls) == 2


async def test_login_email_throttle_dimension_bounds_ip_rotation(
    client, session_factory, monkeypatch
) -> None:
    """The per-email budget applies even when every failure arrives from a
    fresh source address, which the per-IP dimension alone cannot bound."""
    await seed_admin(session_factory)
    monkeypatch.setattr(
        "comraide.admin.auth._THROTTLE_MAX_ATTEMPTS", 1000
    )
    for _ in range(20):
        response = client.post(
            "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"}
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert blocked.status_code == 429


async def test_login_throttling_after_repeated_failures(client, session_factory) -> None:
    await seed_admin(session_factory)
    for _ in range(5):
        response = client.post(
            "/api/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"}
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert blocked.status_code == 429


async def test_admin_crud_and_protections(client, session_factory) -> None:
    first_id = await seed_admin(session_factory)
    login(client)

    created = client.post(
        "/api/admins",
        json={"email": "Second@Example.com", "password": "another-password-1"},
    )
    assert created.status_code == 201, created.text
    second_id = created.json()["id"]
    assert created.json()["email"] == "second@example.com"

    duplicate = client.post(
        "/api/admins",
        json={"email": "second@example.com", "password": "another-password-1"},
    )
    assert duplicate.status_code == 409

    short_password = client.post(
        "/api/admins",
        json={"email": "third@example.com", "password": "short"},
    )
    assert short_password.status_code == 422

    listed = client.get("/api/admins")
    assert listed.status_code == 200
    emails = [entry["email"] for entry in listed.json()]
    assert emails == [ADMIN_EMAIL, "second@example.com"]

    self_delete = client.delete(f"/api/admins/{first_id}")
    assert self_delete.status_code == 400

    delete_second = client.delete(f"/api/admins/{second_id}")
    assert delete_second.status_code == 204

    last_admin_delete = client.delete(f"/api/admins/{first_id}")
    assert last_admin_delete.status_code == 400

    reset = client.post(f"/api/admins/{first_id}/password", json={"password": "brand-new-password"})
    assert reset.status_code == 204
    client.post("/api/auth/logout")
    old_login = client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert old_login.status_code == 401
    login(client, password="brand-new-password")

    missing = client.delete("/api/admins/999")
    assert missing.status_code == 404


async def test_admin_endpoints_reject_unauthenticated(client, session_factory) -> None:
    await seed_admin(session_factory)
    assert client.get("/api/admins").status_code == 401
    assert client.get("/api/telegram-users").status_code == 401
    assert client.get("/api/telegram-users/42/messages").status_code == 401


async def test_telegram_users_list_with_message_counts(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(
        session_factory,
        user_id=42,
        message_count=3,
        username="runner",
        first_name="Ran",
        last_name="Ner",
    )
    await seed_user_with_messages(session_factory, user_id=43, message_count=0)
    login(client)

    response = client.get("/api/telegram-users")
    assert response.status_code == 200
    entries = response.json()
    assert len(entries) == 2
    first = next(entry for entry in entries if entry["telegram_user_id"] == 42)
    second = next(entry for entry in entries if entry["telegram_user_id"] == 43)
    assert first["message_count"] == 3
    assert second["message_count"] == 0
    assert first["language_code"] == "en"
    assert (first["username"], first["first_name"], first["last_name"]) == (
        "runner",
        "Ran",
        "Ner",
    )
    assert (second["username"], second["first_name"], second["last_name"]) == (None, None, None)


async def test_telegram_user_detail_endpoint(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(
        session_factory,
        user_id=42,
        message_count=3,
        username="runner",
        first_name="Ran",
        last_name=None,
    )
    login(client)

    response = client.get("/api/telegram-users/42")
    assert response.status_code == 200
    detail = response.json()
    assert detail["telegram_user_id"] == 42
    assert detail["message_count"] == 3
    assert (detail["username"], detail["first_name"], detail["last_name"]) == (
        "runner",
        "Ran",
        None,
    )

    unknown = client.get("/api/telegram-users/999")
    assert unknown.status_code == 404

    client.post("/api/auth/logout")
    unauthenticated = client.get("/api/telegram-users/42")
    assert unauthenticated.status_code == 401


async def test_user_messages_paginated_newest_first(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=45, with_events=True)
    login(client)

    first_page = client.get("/api/telegram-users/42/messages?page=1")
    assert first_page.status_code == 200
    payload = first_page.json()
    assert payload["total"] == 45
    assert payload["pages"] == 3
    assert payload["per_page"] == 20
    assert len(payload["items"]) == 20

    # Page 1 is the newest slice, displayed oldest-to-newest within the page.
    bodies = [item["body"] for item in payload["items"]]
    assert bodies[0] == "message number 26"
    assert bodies[-1] == "message number 45"

    # The last page carries the oldest messages, still in ascending order.
    last_page = client.get("/api/telegram-users/42/messages?page=3")
    assert len(last_page.json()["items"]) == 5
    assert last_page.json()["items"][0]["body"] == "message number 1"
    assert last_page.json()["items"][-1]["body"] == "message number 5"

    first_message = last_page.json()["items"][0]
    assert first_message["direction"] == "inbound"
    assert len(first_message["events"]) == 2
    parent = next(event for event in first_message["events"] if event["parent_id"] is None)
    child = next(event for event in first_message["events"] if event["parent_id"] is not None)
    assert parent["tags"] == ["workout"]
    assert child["parent_id"] == parent["id"]
    assert child["tags"] == ["workout", "squats"]
    assert child["data"] == {"exercise": "squats", "reps": 8}
    assert child["event_date"] == "2026-01-01"

    middle_page = client.get("/api/telegram-users/42/messages?page=2")
    middle_bodies = [item["body"] for item in middle_page.json()["items"]]
    assert middle_bodies[0] == "message number 6"
    assert middle_bodies[-1] == "message number 25"

    unknown = client.get("/api/telegram-users/999/messages")
    assert unknown.status_code == 404


async def test_user_facts_endpoint_returns_memory(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=1)
    async with session_factory() as session:
        session.add(
            UserFactRow(user_id=42, name="location", value="Mexico"),
        )
        session.add(
            UserFactRow(user_id=42, name="age", value="35"),
        )
        await session.commit()
    login(client)

    response = client.get("/api/telegram-users/42/facts")
    assert response.status_code == 200
    facts = response.json()
    assert [(fact["name"], fact["value"]) for fact in facts] == [
        ("age", "35"),
        ("location", "Mexico"),
    ]
    assert all(fact["updated_at"] for fact in facts)

    unknown = client.get("/api/telegram-users/999/facts")
    assert unknown.status_code == 404

    client.post("/api/auth/logout")
    unauthenticated = client.get("/api/telegram-users/42/facts")
    assert unauthenticated.status_code == 401


async def test_user_reminders_endpoint_returns_active_reminders(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=2)
    fire = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    async with session_factory() as session:
        message_rows = await session.execute(
            select(MessageRow)
            .join(ChannelRow, ChannelRow.id == MessageRow.channel_id)
            .where(ChannelRow.user_id == 42)
            .order_by(MessageRow.external_id)
        )
        first_message, second_message = [row.id for row in message_rows.scalars()]
        session.add(
            ReminderRow(
                message_id=first_message,
                user_id=42,
                body="pay for the phone",
                cron=None,
                next_fire_at=fire,
                timezone="UTC",
                status="active",
            )
        )
        session.add(
            ReminderRow(
                message_id=second_message,
                user_id=42,
                body="check the gas",
                cron="0 9 21 * *",
                next_fire_at=fire.replace(hour=9),
                timezone="UTC",
                status="active",
            )
        )
        session.add(
            ReminderRow(
                message_id=second_message,
                user_id=42,
                body="cancelled one",
                cron=None,
                next_fire_at=fire,
                timezone="UTC",
                status="cancelled",
            )
        )
        await session.commit()
    login(client)

    response = client.get("/api/telegram-users/42/reminders")
    assert response.status_code == 200
    reminders = response.json()
    assert [(reminder["body"], reminder["cron"]) for reminder in reminders] == [
        ("check the gas", "0 9 21 * *"),
        ("pay for the phone", None),
    ]
    assert all(reminder["next_fire_at"] for reminder in reminders)
    assert all(reminder["timezone"] == "UTC" for reminder in reminders)

    unknown = client.get("/api/telegram-users/999/reminders")
    assert unknown.status_code == 404

    client.post("/api/auth/logout")
    unauthenticated = client.get("/api/telegram-users/42/reminders")
    assert unauthenticated.status_code == 401


async def test_static_spa_serving_and_api_404(session_factory, admin_settings, tmp_path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text("<html><body>spa-root</body></html>")
    (assets / "app.js").write_text("console.log(1)")
    app = create_app(
        settings=admin_settings,
        session_factory=session_factory,
        session_secret="test-secret",
        static_dir=tmp_path,
    )
    with TestClient(app) as static_client:
        root = static_client.get("/")
        assert root.status_code == 200
        assert "spa-root" in root.text

        deep_link = static_client.get("/users/42")
        assert deep_link.status_code == 200
        assert "spa-root" in deep_link.text

        asset = static_client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "console.log" in asset.text

        unknown_api = static_client.get("/api/nonexistent")
        assert unknown_api.status_code == 404
        assert unknown_api.headers["content-type"].startswith("application/json")

        traversal = static_client.get("/../../etc/passwd")
        assert traversal.status_code in {200, 404}
        assert "root:" not in traversal.text

        for encoded in ("/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc%2fpasswd"):
            attack = static_client.get(encoded)
            assert attack.status_code in {200, 404}
            assert "root:" not in attack.text


async def test_create_admin_account_persists_and_rejects_duplicates(
    session_factory,
) -> None:
    admin_id = await cli.create_admin_account(
        "cli@example.com", "long-enough-password", session_factory=session_factory
    )
    assert admin_id > 0
    async with session_factory() as session:
        rows = await session.execute(select(AdminRow).where(AdminRow.email == "cli@example.com"))
        admin = rows.scalar_one()
        assert admin.password_hash != "long-enough-password"
        assert admin.password_hash.startswith("$argon2")

    duplicate = await cli.create_admin_account(
        "cli@example.com", "long-enough-password", session_factory=session_factory
    )
    assert duplicate is None


def test_create_admin_cli_input_validation(monkeypatch) -> None:
    monkeypatch.setattr(
        "sys.argv", ["create_admin", "invalid-email", "--password", "long-enough-password"]
    )
    assert cli.main() == 2

    monkeypatch.setattr("sys.argv", ["create_admin", "valid@example.com", "--password", "short"])
    assert cli.main() == 2


@pytest.mark.asyncio
async def test_block_marks_user_and_unblock_clears(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=1)
    login(client)

    response = client.post("/api/telegram-users/42/block")
    assert response.status_code == 204, response.text

    async with session_factory() as session:
        blocked = await session.scalar(select(UserRow.blocked_at).where(UserRow.id == 42))
        assert blocked is not None

    listed = client.get("/api/telegram-users").json()
    assert listed[0]["blocked_at"] is not None

    response = client.post("/api/telegram-users/42/unblock")
    assert response.status_code == 204, response.text
    async with session_factory() as session:
        cleared = await session.scalar(select(UserRow.blocked_at).where(UserRow.id == 42))
        assert cleared is None
    assert client.get("/api/telegram-users").json()[0]["blocked_at"] is None


@pytest.mark.asyncio
async def test_block_missing_user_is_not_found(client, session_factory) -> None:
    await seed_admin(session_factory)
    login(client)
    assert client.post("/api/telegram-users/999/block").status_code == 404
    assert client.post("/api/telegram-users/999/unblock").status_code == 404
    assert client.delete("/api/telegram-users/999").status_code == 404


@pytest.mark.asyncio
async def test_user_moderation_requires_authentication(client, session_factory) -> None:
    assert client.post("/api/telegram-users/42/block").status_code == 401
    assert client.post("/api/telegram-users/42/unblock").status_code == 401
    assert client.delete("/api/telegram-users/42").status_code == 401


@pytest.mark.asyncio
async def test_delete_user_removes_every_artifact(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=2, with_events=True)
    login(client)

    async with session_factory() as session:
        first_message = await session.scalar(
            select(MessageRow.id).order_by(MessageRow.id).limit(1)
        )
        session.add(
            ReminderRow(
                message_id=first_message,
                user_id=42,
                body="stretch",
                cron=None,
                next_fire_at=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
                timezone="UTC",
                status="active",
            )
        )
        session.add(UserFactRow(user_id=42, name="location", value="Berlin"))
        await session.commit()

    response = client.delete("/api/telegram-users/42")
    assert response.status_code == 204, response.text

    async with session_factory() as session:
        assert await session.scalar(select(UserRow)) is None
        assert await session.scalar(select(ChannelRow)) is None
        assert await session.scalar(select(MessageRow)) is None
        assert await session.scalar(select(EventRow)) is None
        assert await session.scalar(select(ReminderRow)) is None
        assert await session.scalar(select(UserFactRow)) is None


@pytest.mark.asyncio
async def test_delete_user_leaves_other_users_intact(client, session_factory) -> None:
    await seed_admin(session_factory)
    await seed_user_with_messages(session_factory, user_id=42, message_count=1)
    await seed_user_with_messages(session_factory, user_id=7, message_count=2)
    login(client)

    assert client.delete("/api/telegram-users/42").status_code == 204

    async with session_factory() as session:
        remaining = await session.scalars(select(UserRow.id))
        assert list(remaining) == [7]
        messages = await session.scalars(select(MessageRow))
        assert len(list(messages)) == 2
