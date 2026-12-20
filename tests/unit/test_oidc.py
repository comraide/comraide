"""Unit tests of the provider-generic OIDC sign-in machinery."""

import base64
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from comraide.userweb.oidc import (
    AuthProvider,
    ExternalIdentity,
    LiveOidcClient,
    OidcError,
    authorization_url,
    generate_flow_material,
    map_telegram_claims,
    pkce_challenge,
    telegram_provider,
)

PROVIDER = AuthProvider(
    key="telegram",
    issuer="https://oauth.telegram.org",
    authorization_endpoint="https://oauth.telegram.org/auth",
    token_endpoint="https://oauth.telegram.org/token",
    jwks_uri="https://oauth.telegram.org/.well-known/jwks.json",
    client_id="123456789",
    client_secret="secret",
    scope="openid profile telegram:bot_access",
)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> LiveOidcClient:
    return LiveOidcClient(PROVIDER, map_telegram_claims, http_transport=transport)


class StaticJwks:
    def __init__(self, public_key: object) -> None:
        self._key = public_key

    def get_signing_key_from_jwt(self, token: str) -> object:
        class Key:
            key = self._key

        return Key()


def rsa_keypair() -> tuple[object, object]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


def sign_token(private_key: object, claims: dict[str, object]) -> str:
    return pyjwt.encode(claims, private_key, algorithm="RS256")


def valid_claims(private_nonce: str = "nonce-1") -> dict[str, object]:
    now = int(time.time())
    return {
        "iss": PROVIDER.issuer,
        "aud": PROVIDER.client_id,
        "sub": "opaque-subject",
        "iat": now,
        "exp": now + 600,
        "nonce": private_nonce,
        "id": 424242,
        "given_name": "Ada",
        "family_name": "Lovelace",
        "preferred_username": "ada",
    }


def test_authorization_url_carries_pkce_state_nonce_and_scopes() -> None:
    url = authorization_url(
        PROVIDER,
        redirect_uri="https://user.example.com/api/auth/telegram/callback",
        state="state-1",
        nonce="nonce-1",
        code_challenge="challenge-1",
    )
    split = urlsplit(url)
    assert f"{split.scheme}://{split.netloc}{split.path}" == PROVIDER.authorization_endpoint
    query = parse_qs(split.query)
    assert query["client_id"] == [PROVIDER.client_id]
    assert query["redirect_uri"] == ["https://user.example.com/api/auth/telegram/callback"]
    assert query["response_type"] == ["code"]
    assert query["scope"] == ["openid profile telegram:bot_access"]
    assert query["state"] == ["state-1"]
    assert query["nonce"] == ["nonce-1"]
    assert query["code_challenge"] == ["challenge-1"]
    assert query["code_challenge_method"] == ["S256"]


def test_pkce_challenge_is_base64url_sha256_without_padding() -> None:
    digest = pkce_challenge("verifier")
    assert "=" not in digest
    expected = base64.urlsafe_b64encode(
        __import__("hashlib").sha256(b"verifier").digest()
    ).rstrip(b"=").decode()
    assert digest == expected


def test_flow_material_is_random_and_distinct() -> None:
    first = generate_flow_material()
    second = generate_flow_material()
    assert first != second
    assert all(len(item) > 20 for item in first)


def test_telegram_provider_derives_client_id_from_bot_token() -> None:
    provider = telegram_provider(bot_token="123456789:AAA-secret", client_secret="s")
    assert provider.client_id == "123456789"
    assert provider.issuer == "https://oauth.telegram.org"
    assert "telegram:bot_access" in provider.scope


def test_map_telegram_claims_extracts_normalized_identity() -> None:
    identity = map_telegram_claims(valid_claims())
    assert identity == ExternalIdentity(
        provider="telegram",
        user_external_id=424242,
        username="ada",
        first_name="Ada",
        last_name="Lovelace",
    )


@pytest.mark.parametrize("bad_id", [None, "not-an-int", 0, -5])
def test_map_telegram_claims_rejects_missing_or_invalid_user_id(bad_id: object) -> None:
    claims = valid_claims()
    claims["id"] = bad_id
    with pytest.raises(OidcError):
        map_telegram_claims(claims)


def test_verify_id_token_accepts_valid_token() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    identity = client._verify_id_token(
        sign_token(private, valid_claims()), nonce="nonce-1"
    )
    assert identity.user_external_id == 424242


def test_verify_id_token_rejects_nonce_mismatch() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    with pytest.raises(OidcError):
        client._verify_id_token(sign_token(private, valid_claims()), nonce="other")


def test_verify_id_token_rejects_wrong_signing_key() -> None:
    private, _public = rsa_keypair()
    _other_private, other_public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(other_public)  # type: ignore[attr-defined]
    with pytest.raises(OidcError):
        client._verify_id_token(sign_token(private, valid_claims()), nonce="nonce-1")


def test_verify_id_token_rejects_wrong_audience() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["aud"] = "someone-else"
    with pytest.raises(OidcError):
        client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


def test_verify_id_token_rejects_wrong_issuer() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["iss"] = "https://evil.example.com"
    with pytest.raises(OidcError):
        client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


def test_verify_id_token_rejects_expired_token() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["exp"] = int(time.time()) - 10
    with pytest.raises(OidcError):
        client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


@pytest.mark.asyncio
async def test_exchange_sends_basic_auth_and_pkce_verifier() -> None:
    captured: dict[str, object] = {}

    private, public = rsa_keypair()
    token = sign_token(private, valid_claims())

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers.get("authorization")
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"id_token": token, "access_token": "x"})

    client = make_client(httpx.MockTransport(handler))
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    identity = await client.exchange_and_verify(
        code="code-1",
        redirect_uri="https://user.example.com/api/auth/telegram/callback",
        code_verifier="verifier-1",
        nonce="nonce-1",
    )
    assert identity.user_external_id == 424242
    expected_basic = base64.b64encode(b"123456789:secret").decode()
    assert captured["authorization"] == f"Basic {expected_basic}"
    body = str(captured["body"])
    assert "grant_type=authorization_code" in body
    assert "code=code-1" in body
    assert "code_verifier=verifier-1" in body
    assert "client_id=123456789" in body


@pytest.mark.asyncio
async def test_exchange_rejects_non_200_token_response() -> None:
    client = make_client(httpx.MockTransport(lambda request: httpx.Response(400, json={})))
    with pytest.raises(OidcError):
        await client.exchange_and_verify(
            code="code-1",
            redirect_uri="https://x/callback",
            code_verifier="v",
            nonce="n",
        )


@pytest.mark.asyncio
async def test_exchange_rejects_response_without_id_token() -> None:
    client = make_client(
        httpx.MockTransport(lambda request: httpx.Response(200, json={"access_token": "x"}))
    )
    with pytest.raises(OidcError):
        await client.exchange_and_verify(
            code="code-1",
            redirect_uri="https://x/callback",
            code_verifier="v",
            nonce="n",
        )
