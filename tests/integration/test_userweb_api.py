"""Integration tests of the user-facing web interface: sign-in, sessions, transcript."""

import hashlib
import hmac
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.expression import select
from starlette.testclient import TestClient

from comraide.storage.models import ChannelRow, MessageRow, UserRow
from comraide.userweb.app import create_app

BOT_TOKEN = "test-token"


def telegram_payload(user_id: int = 424242, **extra: object) -> dict[str, object]:
    data: dict[str, object] = {
        "id": user_id,
        "first_name": "Ada",
        "username": "ada",
        "auth_date": int(time.time()),
    }
    data.update(extra)
    check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(data.items())
    )
    secret = hashlib.sha256(BOT_TOKEN.encode()).digest()
    data["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return data


@pytest.fixture
def client(
    session_factory: async_sessionmaker[AsyncSession],
    userweb_settings,
) -> TestClient:
    userweb_settings.allowed_user_ids = frozenset()
    app = create_app(
        settings=userweb_settings,
        session_factory=session_factory,
        session_secret="test-secret",
    )
    with TestClient(app) as test_client:
        yield test_client


async def channel_types(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int,
) -> list[ChannelRow]:
    async with session_factory() as session:
        rows = await session.execute(select(ChannelRow).where(ChannelRow.user_id == user_id))
        return list(rows.scalars().all())


@pytest.mark.asyncio
async def test_telegram_sign_in_provisions_user_and_both_channels(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    response = client.post("/api/auth/telegram", json=telegram_payload())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == 424242
    assert body["username"] == "ada"
    assert "comraide_user_session" in response.cookies

    async with session_factory() as session:
        user = (await session.execute(select(UserRow).where(UserRow.id == 424242))).scalar_one()
        assert user.username == "ada"
    channels = await channel_types(session_factory, 424242)
    kinds = {channel.type for channel in channels}
    assert kinds == {"telegram", "web"}
    telegram = next(channel for channel in channels if channel.type == "telegram")
    assert telegram.external_id == 424242


@pytest.mark.asyncio
async def test_repeat_sign_in_is_idempotent(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    assert client.post("/api/auth/telegram", json=telegram_payload()).status_code == 200
    assert client.post("/api/auth/telegram", json=telegram_payload()).status_code == 200

    channels = await channel_types(session_factory, 424242)
    assert len(channels) == 2


@pytest.mark.asyncio
async def test_existing_bot_user_gains_web_channel_on_sign_in(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="en"))
        await session.flush()
        session.add(ChannelRow(user_id=42, type="telegram", external_id=42))
        await session.commit()

    response = client.post("/api/auth/telegram", json=telegram_payload(user_id=42))
    assert response.status_code == 200, response.text

    channels = await channel_types(session_factory, 42)
    assert {channel.type for channel in channels} == {"telegram", "web"}


@pytest.mark.asyncio
async def test_tampered_signature_is_rejected(client: TestClient) -> None:
    payload = telegram_payload()
    payload["hash"] = "0" * 64
    response = client.post("/api/auth/telegram", json=payload)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_expired_auth_date_is_rejected(client: TestClient) -> None:
    payload = telegram_payload(auth_date=int(time.time()) - 25 * 60 * 60)
    response = client.post("/api/auth/telegram", json=payload)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_allowlist_blocks_unlisted_users(
    session_factory: async_sessionmaker[AsyncSession],
    userweb_settings,
) -> None:
    userweb_settings.allowed_user_ids = frozenset({1, 2, 3})
    app = create_app(settings=userweb_settings, session_factory=session_factory, session_secret="s")
    with TestClient(app) as restricted:
        response = restricted.post("/api/auth/telegram", json=telegram_payload())
    assert response.status_code == 403


async def seed_transcript(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int = 42,
    count: int = 3,
) -> list[int]:
    ids = []
    async with session_factory() as session:
        session.add(UserRow(id=user_id, language_code="en"))
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="telegram", external_id=user_id)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        for index in range(count):
            direction = "inbound" if index % 2 == 0 else "outbound"
            message = MessageRow(
                channel_id=channel.id,
                telegram_message_id=1000 + index,
                direction=direction,
                body=f"message {index}",
                sent_at=sent,
                source_changed_at=sent,
                last_update_id=1000 + index,
                timezone="UTC",
                status="ready" if direction == "inbound" else "ignored",
                generation=1,
            )
            session.add(message)
            await session.flush()
            ids.append(message.id)
        await session.commit()
    return ids


@pytest.mark.asyncio
async def test_transcript_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/messages").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.asyncio
async def test_transcript_returns_newest_first_and_paginates_by_cursor(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed_transcript(session_factory, count=3)
    client.post("/api/auth/telegram", json=telegram_payload(user_id=42))

    response = client.get("/api/messages")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == sorted(ids, reverse=True)
    assert rows[0]["body"] == "message 2"
    assert rows[0]["channel_type"] == "telegram"
    assert {row["direction"] for row in rows} == {"inbound", "outbound"}

    before_id = rows[-1]["id"]
    older = client.get(f"/api/messages?before_id={before_id}")
    assert older.status_code == 200
    assert older.json() == []


@pytest.mark.asyncio
async def test_transcript_excludes_other_users(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_transcript(session_factory, user_id=42, count=2)
    await seed_transcript(session_factory, user_id=7, count=2)
    client.post("/api/auth/telegram", json=telegram_payload(user_id=42))

    rows = client.get("/api/messages").json()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_me_returns_identity_and_locale(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="ru", username="ada", first_name="Ada"))
        await session.commit()
    client.post("/api/auth/telegram", json=telegram_payload(user_id=42))

    response = client.get("/api/auth/me")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["username"] == "ada"
    assert body["locale"] == "ru"


@pytest.mark.asyncio
async def test_logout_invalidates_session(client: TestClient) -> None:
    client.post("/api/auth/telegram", json=telegram_payload())
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.asyncio
async def test_ui_strings_default_english(client: TestClient) -> None:
    response = client.get("/api/i18n")
    assert response.status_code == 200
    body = response.json()
    assert body["locale"] == "en"
    assert body["strings"]["webui.sign_in_with_telegram"] == "Sign in with Telegram"


@pytest.mark.asyncio
async def test_ui_strings_follow_accept_language(client: TestClient) -> None:
    response = client.get("/api/i18n", headers={"accept-language": "es-ES,es;q=0.9,en;q=0.5"})
    body = response.json()
    assert body["locale"] == "es"
    assert body["strings"]["webui.sign_in_with_telegram"] != "Sign in with Telegram"


@pytest.mark.asyncio
async def test_ui_strings_follow_stored_preference_when_signed_in(
    client: TestClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="ru"))
        await session.commit()
    client.post("/api/auth/telegram", json=telegram_payload(user_id=42))

    response = client.get("/api/i18n", headers={"accept-language": "en"})
    assert response.json()["locale"] == "ru"

async def test_static_spa_serving_and_api_404(session_factory, userweb_settings, tmp_path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text("<html><body>userweb-root</body></html>")
    (assets / "app.js").write_text("console.log(1)")
    app = create_app(
        settings=userweb_settings,
        session_factory=session_factory,
        session_secret="test-secret",
        static_dir=tmp_path,
    )
    with TestClient(app) as static_client:
        root = static_client.get("/")
        assert root.status_code == 200
        assert "userweb-root" in root.text

        deep_link = static_client.get("/some/client/route")
        assert deep_link.status_code == 200
        assert "userweb-root" in deep_link.text

        asset = static_client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "console.log" in asset.text

        unknown_api = static_client.get("/api/nonexistent")
        assert unknown_api.status_code == 404
        assert unknown_api.headers["content-type"].startswith("application/json")
