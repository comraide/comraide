"""Integration tests of the user-facing web interface: sign-in, sessions, transcript."""

from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.expression import select
from starlette.testclient import TestClient

from comraide.storage.models import ChannelRow, MessageRow, UserRow
from comraide.userweb.app import create_app
from comraide.userweb.oidc import AuthProvider, ExternalIdentity, OidcError

BOT_TOKEN = "test-token"

TEST_PROVIDER = AuthProvider(
    key="telegram",
    issuer="https://oauth.telegram.org",
    authorization_endpoint="https://oauth.telegram.org/auth",
    token_endpoint="https://oauth.telegram.org/token",
    jwks_uri="https://oauth.telegram.org/.well-known/jwks.json",
    client_id="123456789",
    client_secret="secret",
    scope="openid profile telegram:bot_access",
    id_token_algorithms=("RS256", "ES256", "ES256K", "EdDSA"),
)


class FakeOidcClient:
    """Scriptable provider client: identity per code, or a failure for unknown codes."""

    def __init__(self) -> None:
        self.provider = TEST_PROVIDER
        self.identities: dict[str, ExternalIdentity] = {}
        self.calls: list[dict[str, str]] = []

    async def exchange_and_verify(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
    ) -> ExternalIdentity:
        self.calls.append(
            {
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
                "nonce": nonce,
            }
        )
        identity = self.identities.get(code)
        if identity is None:
            raise OidcError("exchange failed")
        return identity


def identity_for(user_id: int, username: str | None = "ada") -> ExternalIdentity:
    return ExternalIdentity(
        provider="telegram",
        user_external_id=user_id,
        username=username,
        first_name="Ada",
        last_name=None,
    )


@pytest.fixture
def fake_oidc() -> FakeOidcClient:
    return FakeOidcClient()


@pytest.fixture
def client(
    session_factory: async_sessionmaker[AsyncSession],
    userweb_settings,
    fake_oidc: FakeOidcClient,
) -> TestClient:
    userweb_settings.allowed_user_ids = frozenset()
    app = create_app(
        settings=userweb_settings,
        session_factory=session_factory,
        session_secret="test-secret",
        oidc_clients={"telegram": fake_oidc},
    )
    with TestClient(app) as test_client:
        yield test_client


def complete_sign_in(client: TestClient, fake: FakeOidcClient, user_id: int) -> None:
    """Drive the redirect flow exactly as a browser would: start, then callback."""
    fake.identities["code-ok"] = identity_for(user_id)
    start = client.get("/api/auth/telegram/start", follow_redirects=False)
    assert start.status_code == 307
    location = urlsplit(start.headers["location"])
    state = parse_qs(location.query)["state"][0]
    response = client.get(
        f"/api/auth/telegram/callback?code=code-ok&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    assert response.headers["location"].endswith("/")


def begin_flow(client: TestClient) -> str:
    start = client.get("/api/auth/telegram/start", follow_redirects=False)
    assert start.status_code == 307
    location = urlsplit(start.headers["location"])
    return parse_qs(location.query)["state"][0]


async def channel_types(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int,
) -> list[ChannelRow]:
    async with session_factory() as session:
        rows = await session.execute(select(ChannelRow).where(ChannelRow.user_id == user_id))
        return list(rows.scalars().all())


@pytest.mark.asyncio
async def test_start_redirects_to_provider_with_pkce_and_flow_cookie(client: TestClient) -> None:
    start = client.get("/api/auth/telegram/start", follow_redirects=False)
    assert start.status_code == 307
    location = urlsplit(start.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://oauth.telegram.org/auth"
    )
    query = parse_qs(location.query)
    assert query["client_id"] == ["123456789"]
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["openid profile telegram:bot_access"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"][0].endswith("/api/auth/telegram/callback")
    assert query["state"][0]
    assert query["nonce"][0]
    assert "comraide_oidc_flow" in client.cookies


@pytest.mark.asyncio
async def test_unknown_provider_is_not_found(client: TestClient) -> None:
    assert client.get("/api/auth/google/start", follow_redirects=False).status_code == 404
    assert client.get("/api/auth/google/callback", follow_redirects=False).status_code == 404


@pytest.mark.asyncio
async def test_telegram_sign_in_provisions_user_and_both_channels(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_oidc.identities["code-ok"] = identity_for(424242)
    state = begin_flow(client)
    response = client.get(
        f"/api/auth/telegram/callback?code=code-ok&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    assert response.headers["location"].endswith("/")
    assert "comraide_user_session" in client.cookies
    # The flow cookie is single-use and must be gone whatever happens next.
    assert "comraide_oidc_flow" not in client.cookies

    async with session_factory() as session:
        user = (await session.execute(select(UserRow).where(UserRow.id == 424242))).scalar_one()
        assert user.username == "ada"
    channels = await channel_types(session_factory, 424242)
    kinds = {channel.type for channel in channels}
    assert kinds == {"telegram", "web"}
    telegram = next(channel for channel in channels if channel.type == "telegram")
    assert telegram.external_id == 424242

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["id"] == 424242


@pytest.mark.asyncio
async def test_callback_rejects_state_mismatch(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    begin_flow(client)
    response = client.get(
        "/api/auth/telegram/callback?code=code-ok&state=wrong-state",
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert "auth_error=signin_failed" in response.headers["location"]
    assert "comraide_user_session" not in client.cookies
    assert fake_oidc.calls == []


@pytest.mark.asyncio
async def test_callback_rejects_missing_flow_cookie(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    response = client.get(
        "/api/auth/telegram/callback?code=code-ok&state=whatever",
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert "auth_error=signin_failed" in response.headers["location"]
    assert fake_oidc.calls == []


@pytest.mark.asyncio
async def test_callback_rejects_failed_exchange(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    state = begin_flow(client)
    response = client.get(
        f"/api/auth/telegram/callback?code=unknown-code&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 307
    assert "auth_error=signin_failed" in response.headers["location"]
    assert "comraide_user_session" not in client.cookies


@pytest.mark.asyncio
async def test_flow_cookie_is_single_use(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    fake_oidc.identities["code-ok"] = identity_for(424242)
    state = begin_flow(client)
    first = client.get(
        f"/api/auth/telegram/callback?code=code-ok&state={state}",
        follow_redirects=False,
    )
    assert first.status_code == 307
    # Replaying the same browser navigation must fail: the flow state is gone.
    calls_before = len(fake_oidc.calls)
    replay = client.get(
        f"/api/auth/telegram/callback?code=code-ok&state={state}",
        follow_redirects=False,
    )
    assert "auth_error=signin_failed" in replay.headers["location"]
    assert len(fake_oidc.calls) == calls_before


@pytest.mark.asyncio
async def test_repeat_sign_in_is_idempotent(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    complete_sign_in(client, fake_oidc, 424242)
    complete_sign_in(client, fake_oidc, 424242)

    channels = await channel_types(session_factory, 424242)
    assert len(channels) == 2


@pytest.mark.asyncio
async def test_existing_bot_user_gains_web_channel_on_sign_in(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="en"))
        await session.flush()
        session.add(ChannelRow(user_id=42, type="telegram", external_id=42))
        await session.commit()

    complete_sign_in(client, fake_oidc, 42)

    channels = await channel_types(session_factory, 42)
    assert {channel.type for channel in channels} == {"telegram", "web"}


@pytest.mark.asyncio
async def test_allowlist_blocks_unlisted_users(
    session_factory: async_sessionmaker[AsyncSession],
    userweb_settings,
) -> None:
    userweb_settings.allowed_user_ids = frozenset({1, 2, 3})
    fake = FakeOidcClient()
    fake.identities["code-ok"] = identity_for(424242)
    app = create_app(
        settings=userweb_settings,
        session_factory=session_factory,
        session_secret="s",
        oidc_clients={"telegram": fake},
    )
    with TestClient(app) as restricted:
        start = restricted.get("/api/auth/telegram/start", follow_redirects=False)
        state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
        response = restricted.get(
            f"/api/auth/telegram/callback?code=code-ok&state={state}",
            follow_redirects=False,
        )
        assert response.status_code == 307
        assert "auth_error=access_denied" in response.headers["location"]
        assert "comraide_user_session" not in restricted.cookies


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
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed_transcript(session_factory, count=3)
    complete_sign_in(client, fake_oidc, 42)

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
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_transcript(session_factory, user_id=42, count=2)
    await seed_transcript(session_factory, user_id=7, count=2)
    complete_sign_in(client, fake_oidc, 42)

    rows = client.get("/api/messages").json()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_me_returns_identity_and_locale(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="ru", username="ada", first_name="Ada"))
        await session.commit()
    complete_sign_in(client, fake_oidc, 42)

    response = client.get("/api/auth/me")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["username"] == "ada"
    assert body["locale"] == "ru"


@pytest.mark.asyncio
async def test_logout_invalidates_session(client: TestClient, fake_oidc: FakeOidcClient) -> None:
    complete_sign_in(client, fake_oidc, 424242)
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
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        session.add(UserRow(id=42, language_code="ru"))
        await session.commit()
    complete_sign_in(client, fake_oidc, 42)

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
