"""Integration tests of the user-facing web interface: sign-in, sessions, transcript."""

from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.expression import select
from starlette.testclient import TestClient

from comraide.storage.models import ChannelRow, EventRow, MessageRow, ReminderRow, UserRow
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
                external_id=1000 + index,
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


async def seed_event_group(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: int = 42,
    filler_count: int = 0,
) -> tuple[int, list[int], list[int]]:
    """One ongoing parent message, two continuation messages and unrelated rows."""
    async with session_factory() as session:
        session.add(UserRow(id=user_id, language_code="en"))
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="telegram", external_id=user_id)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

        def inbound(external_id: int, body: str) -> MessageRow:
            return MessageRow(
                channel_id=channel.id,
                external_id=external_id,
                direction="inbound",
                body=body,
                sent_at=sent,
                source_changed_at=sent,
                last_update_id=external_id,
                timezone="UTC",
                status="ready",
                generation=1,
            )

        parent = inbound(1000, "Started a workout")
        session.add(parent)
        await session.flush()
        children = [
            inbound(1001, "Bench press 60kg 4x8"),
            inbound(1002, "Squats 80kg 4x8"),
        ]
        session.add_all(children)
        await session.flush()
        filler_ids = []
        for index in range(filler_count):
            filler = inbound(1100 + index, f"unrelated {index}")
            session.add(filler)
            await session.flush()
            filler_ids.append(filler.id)

        parent_event = EventRow(
            message_id=parent.id,
            parent_id=None,
            tags=["workout"],
            event_date=date(2026, 1, 1),
            data={},
            started_at=sent,
            finish_label="Finish workout",
        )
        session.add(parent_event)
        await session.flush()
        for child, tag in zip(children, ["bench-press", "squats"], strict=True):
            session.add(
                EventRow(
                    message_id=child.id,
                    parent_id=parent_event.id,
                    tags=["workout", tag],
                    event_date=date(2026, 1, 1),
                    data={"exercise": tag},
                )
            )
        await session.commit()
        return parent.id, [child.id for child in children], filler_ids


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
async def test_transcript_feed_pages_event_groups_as_units_and_eager_loads_children(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    parent_id, child_ids, _ = await seed_event_group(session_factory, filler_count=29)
    complete_sign_in(client, fake_oidc, 42)

    response = client.get("/api/messages")
    assert response.status_code == 200, response.text
    rows = response.json()
    by_id = {row["id"]: row for row in rows}

    assert len(rows) == 32
    assert parent_id in by_id
    assert all(child_id in by_id for child_id in child_ids)
    assert by_id[parent_id]["event_child_message_ids"] == child_ids
    for child_id in child_ids:
        assert by_id[child_id]["event_parent_message_id"] == parent_id
    assert [row["id"] for row in rows] == sorted(by_id, reverse=True)


@pytest.mark.asyncio
async def test_transcript_forward_poll_carries_group_context_with_a_child_answer(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    parent_id, child_ids, _ = await seed_event_group(session_factory)
    child_id = child_ids[0]
    complete_sign_in(client, fake_oidc, 42)

    async with session_factory() as session:
        child = await session.get(MessageRow, child_id)
        assert child is not None
        sent = datetime(2026, 1, 1, 12, 1, tzinfo=UTC)
        answer = MessageRow(
            channel_id=child.channel_id,
            external_id=9000,
            direction="outbound",
            body="Saved: workout, bench-press",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=None,
            timezone="UTC",
            status="ignored",
            generation=0,
            in_reply_to_id=child_id,
        )
        session.add(answer)
        await session.commit()
        answer_id = answer.id

    rows = client.get(f"/api/messages?after_id={child_id}").json()
    assert [row["id"] for row in rows] == [parent_id, *child_ids, answer_id]
    assert rows[0]["event_child_message_ids"] == child_ids
    assert rows[1]["event_parent_message_id"] == parent_id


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

        # Percent-encoded traversal survives client-side normalization and
        # reaches the handler raw; containment must hold either way.
        for encoded in ("/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc%2fpasswd"):
            attack = static_client.get(encoded)
            assert attack.status_code in {200, 404}
            assert "root:" not in attack.text


async def seed_web_message(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int = 42,
    body: str = "Ran 5 km",
    external_id: int = 1,
) -> int:
    """One ready inbound web message with its web channel; returns the row id."""
    async with session_factory() as session:
        session.add(UserRow(id=user_id, language_code="en"))
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="web", external_id=None)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        message = MessageRow(
            channel_id=channel.id,
            external_id=external_id,
            direction="inbound",
            body=body,
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=None,
            timezone="UTC",
            status="ready",
            generation=1,
        )
        session.add(message)
        await session.flush()
        await session.commit()
        return message.id


@pytest.mark.asyncio
async def test_send_requires_authentication(client: TestClient) -> None:
    assert client.post("/api/messages", json={"body": "hi"}).status_code == 401


@pytest.mark.asyncio
async def test_send_journals_web_message_as_pending(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    complete_sign_in(client, fake_oidc, 42)

    response = client.post("/api/messages", json={"body": "Ran 5 km in the morning"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["direction"] == "inbound"
    assert body["body"] == "Ran 5 km in the morning"
    assert body["channel_type"] == "web"
    assert body["status"] == "pending"

    async with session_factory() as session:
        row = await session.get(MessageRow, body["id"])
        assert row is not None
        assert row.direction == "inbound"
        assert row.status == "pending"
        channel = await session.get(ChannelRow, row.channel_id)
        assert channel is not None
        assert channel.type == "web"
        assert channel.user_id == 42


@pytest.mark.asyncio
async def test_send_rejects_empty_and_oversized_bodies(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    complete_sign_in(client, fake_oidc, 42)
    assert client.post("/api/messages", json={"body": ""}).status_code == 422
    assert client.post("/api/messages", json={"body": "x" * 4097}).status_code == 422


@pytest.mark.asyncio
async def test_send_command_is_answered_inline_as_ignored(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    complete_sign_in(client, fake_oidc, 42)

    response = client.post("/api/messages", json={"body": "/start"})
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ignored"

    async with session_factory() as session:
        rows = await session.scalars(
            select(MessageRow).where(MessageRow.direction == "outbound")
        )
        answers = list(rows)
        assert len(answers) == 1
        assert answers[0].in_reply_to_id == response.json()["id"]
        channel = await session.get(ChannelRow, answers[0].channel_id)
        assert channel is not None
        assert channel.type == "web"


@pytest.mark.asyncio
async def test_edit_requeues_changed_text_and_preserves_send_time(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    message_id = await seed_web_message(session_factory, body="Ran 5 km")
    complete_sign_in(client, fake_oidc, 42)

    response = client.put(f"/api/messages/{message_id}", json={"body": "Ran 7 km"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["body"] == "Ran 7 km"
    assert body["status"] == "pending"
    assert body["sent_at"].startswith("2026-01-01T12:00")

    async with session_factory() as session:
        row = await session.get(MessageRow, message_id)
        assert row is not None
        assert row.body == "Ran 7 km"
        assert row.status == "pending"
        assert row.generation == 2
        assert row.sent_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_edit_unchanged_text_keeps_status(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    message_id = await seed_web_message(session_factory, body="Ran 5 km")
    complete_sign_in(client, fake_oidc, 42)

    response = client.put(f"/api/messages/{message_id}", json={"body": "Ran 5 km"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready"

    async with session_factory() as session:
        row = await session.get(MessageRow, message_id)
        assert row is not None
        assert row.status == "ready"
        assert row.generation == 1


@pytest.mark.asyncio
async def test_edit_foreign_or_missing_message_is_not_found(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    complete_sign_in(client, fake_oidc, 42)
    foreign_id = await seed_web_message(session_factory, user_id=7, external_id=2)

    assert client.put(f"/api/messages/{foreign_id}", json={"body": "x"}).status_code == 404
    assert client.put("/api/messages/999999", json={"body": "x"}).status_code == 404

    async with session_factory() as session:
        row = await session.get(MessageRow, foreign_id)
        assert row is not None
        assert row.body == "Ran 5 km"


@pytest.mark.asyncio
async def test_delete_removes_message_answers_and_artifacts(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    message_id = await seed_web_message(session_factory)
    complete_sign_in(client, fake_oidc, 42)

    async with session_factory() as session:
        channel = await session.scalar(
            select(ChannelRow).where(ChannelRow.user_id == 42, ChannelRow.type == "web")
        )
        assert channel is not None
        sent = datetime(2026, 1, 1, 12, 1, tzinfo=UTC)
        answer = MessageRow(
            channel_id=channel.id,
            external_id=9001,
            direction="outbound",
            body="Logged: running",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=None,
            timezone="UTC",
            status="ignored",
            generation=1,
            in_reply_to_id=message_id,
        )
        session.add(answer)
        session.add(
            EventRow(
                message_id=message_id,
                parent_id=None,
                tags=["workout"],
                event_date=datetime(2026, 1, 1, tzinfo=UTC).date(),
                data={},
            )
        )
        session.add(
            ReminderRow(
                message_id=message_id,
                user_id=42,
                body="stretch",
                cron=None,
                next_fire_at=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
                timezone="UTC",
                status="active",
            )
        )
        await session.commit()

    response = client.delete(f"/api/messages/{message_id}")
    assert response.status_code == 204, response.text

    async with session_factory() as session:
        assert await session.get(MessageRow, message_id) is None
        outbound = select(MessageRow).where(MessageRow.direction == "outbound")
        assert await session.scalar(outbound) is None
        assert await session.scalar(select(EventRow)) is None
        assert await session.scalar(select(ReminderRow)) is None


@pytest.mark.asyncio
async def test_delete_independent_outbound_row(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # a reminder notification is an independent outbound row: it deletes on its
    # own while the reminder it references keeps living
    message_id = await seed_web_message(session_factory)
    complete_sign_in(client, fake_oidc, 42)

    async with session_factory() as session:
        channel = await session.scalar(
            select(ChannelRow).where(ChannelRow.user_id == 42, ChannelRow.type == "web")
        )
        assert channel is not None
        sent = datetime(2026, 1, 1, 12, 1, tzinfo=UTC)
        session.add(
            ReminderRow(
                message_id=message_id,
                user_id=42,
                body="stretch",
                cron=None,
                next_fire_at=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
                timezone="UTC",
                status="active",
            )
        )
        await session.flush()
        reminder = await session.scalar(select(ReminderRow))
        assert reminder is not None
        notification = MessageRow(
            channel_id=channel.id,
            external_id=9002,
            direction="outbound",
            body="Reminder: stretch",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=None,
            timezone="UTC",
            status="ignored",
            generation=1,
            reminder_id=reminder.id,
        )
        session.add(notification)
        await session.commit()
        notification_id = notification.id

    response = client.delete(f"/api/messages/{notification_id}")
    assert response.status_code == 204, response.text

    async with session_factory() as session:
        assert await session.get(MessageRow, notification_id) is None
        # the reminder survives: notifications are artifacts of it, not owners
        assert await session.scalar(select(ReminderRow)) is not None
        # the source message is untouched as well
        assert await session.get(MessageRow, message_id) is not None


@pytest.mark.asyncio
async def test_delete_answer_row_is_not_found(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # answer rows are never deleted directly: they are artifacts collected
    # with their source message
    message_id = await seed_web_message(session_factory)
    complete_sign_in(client, fake_oidc, 42)

    async with session_factory() as session:
        channel = await session.scalar(
            select(ChannelRow).where(ChannelRow.user_id == 42, ChannelRow.type == "web")
        )
        assert channel is not None
        sent = datetime(2026, 1, 1, 12, 1, tzinfo=UTC)
        answer = MessageRow(
            channel_id=channel.id,
            external_id=9003,
            direction="outbound",
            body="Logged: running",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=None,
            timezone="UTC",
            status="ignored",
            generation=1,
            in_reply_to_id=message_id,
        )
        session.add(answer)
        await session.commit()
        answer_id = answer.id

    assert client.delete(f"/api/messages/{answer_id}").status_code == 404

    async with session_factory() as session:
        assert await session.get(MessageRow, answer_id) is not None


@pytest.mark.asyncio
async def test_delete_foreign_or_missing_message_is_not_found(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    complete_sign_in(client, fake_oidc, 42)
    foreign_id = await seed_web_message(session_factory, user_id=7, external_id=3)

    assert client.delete(f"/api/messages/{foreign_id}").status_code == 404
    assert client.delete("/api/messages/999999").status_code == 404

    async with session_factory() as session:
        assert await session.get(MessageRow, foreign_id) is not None


@pytest.mark.asyncio
async def test_transcript_after_id_polls_forward_oldest_first(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed_transcript(session_factory, count=3)
    complete_sign_in(client, fake_oidc, 42)

    rows = client.get(f"/api/messages?after_id={ids[0]}").json()
    assert [row["id"] for row in rows] == sorted(ids[1:])
    assert rows[0]["status"] in {"ready", "ignored"}

    assert client.get(f"/api/messages?after_id={ids[-1]}").json() == []


@pytest.mark.asyncio
async def test_transcript_watermark_returns_rows_rewritten_in_place(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An answer rewritten in place keeps its id, so forward polling must find
    it through the source watermark — otherwise open clients never see it."""
    ids = await seed_transcript(session_factory, count=3)
    complete_sign_in(client, fake_oidc, 42)

    rewritten = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    async with session_factory() as session:
        await session.execute(
            sql_update(MessageRow)
            .where(MessageRow.id == ids[0])
            .values(body="rewritten answer", source_changed_at=rewritten)
        )
        await session.commit()

    rows = client.get(
        f"/api/messages?after_id={ids[-1]}&changed_since=2026-01-01T12:00:00Z"
    ).json()
    assert [row["id"] for row in rows] == [ids[0]]
    assert rows[0]["body"] == "rewritten answer"
    assert rows[0]["source_changed_at"] is not None

    # Without the watermark the same poll sees nothing, proving the dimension matters.
    assert client.get(f"/api/messages?after_id={ids[-1]}").json() == []


@pytest.mark.asyncio
async def test_send_from_blocked_user_is_forbidden_and_unstored(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_web_message(session_factory)
    complete_sign_in(client, fake_oidc, 42)
    async with session_factory() as session:
        await session.execute(
            sql_update(UserRow).where(UserRow.id == 42).values(blocked_at=datetime.now(UTC))
        )
        await session.commit()

    response = client.post("/api/messages", json={"body": "Ran 5 km"})
    assert response.status_code == 403, response.text

    async with session_factory() as session:
        rows = await session.scalars(select(MessageRow))
        assert len(list(rows)) == 1  # only the seeded one
async def seed_ongoing_event(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int = 42,
    finish_label: str = "Finish workout",
) -> int:
    """One user with an open continuous event; returns the event id."""
    async with session_factory() as session:
        session.add(UserRow(id=user_id, language_code="en"))
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="telegram", external_id=user_id)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        message = MessageRow(
            channel_id=channel.id,
            external_id=1000,
            direction="inbound",
            body="started working out",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=1000,
            timezone="UTC",
            status="ready",
            generation=1,
        )
        session.add(message)
        await session.flush()
        event = EventRow(
            message_id=message.id,
            parent_id=None,
            tags=["workout"],
            event_date=sent.date(),
            data={},
            started_at=datetime.now(UTC),
            finish_label=finish_label,
        )
        session.add(event)
        await session.flush()
        event_id = event.id
        await session.commit()
    return event_id


@pytest.mark.asyncio
async def test_ongoing_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/events/ongoing").status_code == 401
    assert client.post("/api/events/ongoing/finish").status_code == 401


@pytest.mark.asyncio
async def test_ongoing_is_null_without_an_open_event(
    client: TestClient,
    fake_oidc: FakeOidcClient,
) -> None:
    complete_sign_in(client, fake_oidc, user_id=42)
    response = client.get("/api/events/ongoing")
    assert response.status_code == 200
    assert response.json() is None


@pytest.mark.asyncio
async def test_ongoing_returns_the_derived_finish_label(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_ongoing_event(session_factory, finish_label="Finish workout")
    complete_sign_in(client, fake_oidc, user_id=42)
    response = client.get("/api/events/ongoing")
    assert response.status_code == 200
    assert response.json() == {"finish_label": "Finish workout"}


@pytest.mark.asyncio
async def test_finish_closes_the_event_once_and_the_button_state_clears(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event_id = await seed_ongoing_event(session_factory)
    complete_sign_in(client, fake_oidc, user_id=42)

    first = client.post("/api/events/ongoing/finish")
    assert first.status_code == 200
    assert first.json() == {"finished": True}
    assert client.get("/api/events/ongoing").json() is None

    second = client.post("/api/events/ongoing/finish")
    assert second.json() == {"finished": False}

    async with session_factory() as session:
        row = await session.get(EventRow, event_id)
        assert row is not None
        assert row.finished_at is not None


@pytest.mark.asyncio
async def test_ongoing_never_crosses_user_boundaries(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    event_id = await seed_ongoing_event(session_factory, user_id=7)
    complete_sign_in(client, fake_oidc, user_id=42)

    assert client.get("/api/events/ongoing").json() is None
    response = client.post("/api/events/ongoing/finish")
    assert response.json() == {"finished": False}

    async with session_factory() as session:
        row = await session.get(EventRow, event_id)
        assert row is not None
        assert row.finished_at is None
async def seed_reminder_notification(
    session_factory: async_sessionmaker[AsyncSession],
    user_id: int = 42,
    meta: dict[str, object] | None = None,
) -> tuple[int, int]:
    """One user message with a reminder plus its delivered notification row.

    Returns (source_message_id, notification_id).
    """
    async with session_factory() as session:
        session.add(UserRow(id=user_id, language_code="en"))
        await session.flush()
        channel = ChannelRow(user_id=user_id, type="telegram", external_id=user_id)
        session.add(channel)
        await session.flush()
        sent = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        source = MessageRow(
            channel_id=channel.id,
            external_id=1000,
            direction="inbound",
            body="remind me to stretch every morning",
            sent_at=sent,
            source_changed_at=sent,
            last_update_id=1000,
            timezone="UTC",
            status="ready",
            generation=1,
        )
        session.add(source)
        await session.flush()
        reminder = ReminderRow(
            message_id=source.id,
            user_id=user_id,
            body="stretch",
            cron="0 8 * * *",
            next_fire_at=datetime(2026, 1, 2, 8, 0, tzinfo=UTC),
            timezone="UTC",
            status="active",
        )
        session.add(reminder)
        await session.flush()
        notification = MessageRow(
            channel_id=channel.id,
            external_id=1001,
            direction="outbound",
            body="Reminder: stretch",
            sent_at=datetime(2026, 1, 2, 8, 0, tzinfo=UTC),
            source_changed_at=datetime(2026, 1, 2, 8, 0, tzinfo=UTC),
            last_update_id=1001,
            timezone="UTC",
            status="ignored",
            generation=1,
            reminder_id=reminder.id,
            meta=meta,
        )
        session.add(notification)
        await session.flush()
        ids = (source.id, notification.id)
        await session.commit()
    return ids


@pytest.mark.asyncio
async def test_notification_rows_carry_the_reminder_source_excerpt(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    source_id, _notification_id = await seed_reminder_notification(session_factory)
    complete_sign_in(client, fake_oidc, user_id=42)

    rows = client.get("/api/messages").json()
    notification = next(row for row in rows if row["direction"] == "outbound")
    assert notification["reminder_source"] == {
        "id": source_id,
        "body": "remind me to stretch every morning",
    }
    source = next(row for row in rows if row["direction"] == "inbound")
    assert source["reminder_source"] is None


@pytest.mark.asyncio
async def test_notification_rows_with_metadata_carry_rendered_html(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_reminder_notification(session_factory, meta={"content": "stretch <daily>"})
    complete_sign_in(client, fake_oidc, user_id=42)

    rows = client.get("/api/messages").json()
    notification = next(row for row in rows if row["direction"] == "outbound")
    html = notification["html"]
    assert html is not None
    assert html.startswith('<div class="reminder-notification">')
    assert "<header>Reminder:</header>" in html
    # Dynamic values are escaped: the content never becomes markup.
    assert "<section>stretch &lt;daily&gt;</section>" in html
    assert notification["body"] == "Reminder: stretch"

    # Plain rows carry no rich rendering.
    source = next(row for row in rows if row["direction"] == "inbound")
    assert source["html"] is None


@pytest.mark.asyncio
async def test_rendered_html_title_follows_the_interface_language(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_reminder_notification(session_factory, meta={"content": "estirar"})
    complete_sign_in(client, fake_oidc, user_id=42)
    async with session_factory() as session:
        await session.execute(
            sql_update(UserRow).where(UserRow.id == 42).values(language_code="es")
        )
        await session.commit()

    rows = client.get("/api/messages").json()
    notification = next(row for row in rows if row["direction"] == "outbound")
    assert "<header>Recordatorio:</header>" in notification["html"]
    assert "<section>estirar</section>" in notification["html"]


@pytest.mark.asyncio
async def test_around_returns_the_window_centered_on_the_target(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed_transcript(session_factory, count=30)
    complete_sign_in(client, fake_oidc, user_id=42)
    target = ids[15]

    rows = client.get(f"/api/messages/around/{target}").json()
    row_ids = [row["id"] for row in rows]
    assert target in row_ids
    assert row_ids == sorted(row_ids)
    position = row_ids.index(target)
    # radius 10: ten neighbors before, ten after when the history allows
    assert position == 10
    assert len(rows) == 21


@pytest.mark.asyncio
async def test_around_clips_the_window_at_history_edges(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    ids = await seed_transcript(session_factory, count=5)
    complete_sign_in(client, fake_oidc, user_id=42)

    rows = client.get(f"/api/messages/around/{ids[1]}").json()
    assert [row["id"] for row in rows] == ids


@pytest.mark.asyncio
async def test_around_is_404_for_foreign_or_missing_messages(
    client: TestClient,
    fake_oidc: FakeOidcClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    foreign = await seed_transcript(session_factory, user_id=7, count=2)
    complete_sign_in(client, fake_oidc, user_id=42)

    assert client.get(f"/api/messages/around/{foreign[0]}").status_code == 404
    assert client.get("/api/messages/around/999999").status_code == 404


@pytest.mark.asyncio
async def test_around_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/messages/around/1").status_code == 401
