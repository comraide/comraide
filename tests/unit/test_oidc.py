"""Unit tests of the provider-generic OIDC sign-in machinery."""

import base64
import gzip
import hashlib
import hmac as hmac_module
import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from jwt.algorithms import RSAAlgorithm

from comraide.userweb.oidc import (
    AuthProvider,
    ExternalIdentity,
    HttpJwks,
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
    id_token_algorithms=("RS256", "ES256", "ES256K", "EdDSA"),
)


def make_client(transport: httpx.AsyncBaseTransport | None = None) -> LiveOidcClient:
    return LiveOidcClient(PROVIDER, map_telegram_claims, http_transport=transport)


class StaticJwks:
    def __init__(self, public_key: object) -> None:
        self._key = public_key

    async def get_signing_key(self, key_id: str) -> object:
        class Key:
            key = self._key

        return Key()


def rsa_keypair() -> tuple[object, object]:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private, private.public_key()


def keypair_for_algorithm(algorithm: str) -> tuple[object, object]:
    if algorithm == "RS256":
        return rsa_keypair()
    if algorithm == "ES256":
        private = ec.generate_private_key(ec.SECP256R1())
    elif algorithm == "ES256K":
        private = ec.generate_private_key(ec.SECP256K1())
    elif algorithm == "EdDSA":
        private = ed25519.Ed25519PrivateKey.generate()
    else:
        raise AssertionError(f"untested algorithm {algorithm}")
    return private, private.public_key()


def sign_token(
    private_key: object,
    claims: dict[str, object],
    algorithm: str = "RS256",
) -> str:
    return pyjwt.encode(
        claims, private_key, algorithm=algorithm, headers={"kid": "test-key-1"}
    )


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


@pytest.mark.parametrize(
    "bad_id",
    [None, "not-an-int", 0, -5, "0", "-5", "042", 4.5, True, ["424242"]],
)
def test_map_telegram_claims_rejects_missing_or_invalid_user_id(bad_id: object) -> None:
    claims = valid_claims()
    claims["id"] = bad_id
    with pytest.raises(OidcError):
        map_telegram_claims(claims)


def test_map_telegram_claims_accepts_string_user_id() -> None:
    """Telegram documents a number but also sends strings in practice."""
    claims = valid_claims()
    claims["id"] = "424242"
    assert map_telegram_claims(claims).user_external_id == 424242


@pytest.mark.asyncio
async def test_verify_id_token_accepts_valid_token() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    identity = await client._verify_id_token(
        sign_token(private, valid_claims()), nonce="nonce-1"
    )
    assert identity.user_external_id == 424242


@pytest.mark.asyncio
@pytest.mark.parametrize("algorithm", ["RS256", "ES256", "ES256K", "EdDSA"])
async def test_verify_id_token_accepts_every_telegram_signing_algorithm(
    algorithm: str,
) -> None:
    """BotFather offers exactly these algorithms and publishes matching JWKS keys."""
    private, public = keypair_for_algorithm(algorithm)
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    identity = await client._verify_id_token(
        sign_token(private, valid_claims(), algorithm=algorithm), nonce="nonce-1"
    )
    assert identity.user_external_id == 424242


@pytest.mark.asyncio
async def test_verify_id_token_rejects_hmac_confusion() -> None:
    """The RSA public key must never be usable as an HMAC secret.

    pyjwt refuses to even encode such a token, so the attack is hand-crafted
    the way a real attacker would craft it, without pyjwt's guardrails.
    """
    _private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    pem = public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)

    def segment(payload: dict[str, object]) -> str:
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = segment({"alg": "HS256", "typ": "JWT", "kid": "test-key-1"})
    body = segment(valid_claims())
    signature = hmac_module.new(
        pem, f"{header}.{body}".encode(), hashlib.sha256
    ).digest()
    confused = f"{header}.{body}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"

    with pytest.raises(OidcError):
        await client._verify_id_token(confused, nonce="nonce-1")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_algorithm_outside_provider_set() -> None:
    """Even with a matching RSA key, an unlisted algorithm like RS384 is refused."""
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    token = pyjwt.encode(
        valid_claims(), private, algorithm="RS384", headers={"kid": "test-key-1"}
    )
    with pytest.raises(OidcError):
        await client._verify_id_token(token, nonce="nonce-1")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_nonce_mismatch() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    with pytest.raises(OidcError):
        await client._verify_id_token(sign_token(private, valid_claims()), nonce="other")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_wrong_signing_key() -> None:
    private, _public = rsa_keypair()
    _other_private, other_public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(other_public)  # type: ignore[attr-defined]
    with pytest.raises(OidcError):
        await client._verify_id_token(sign_token(private, valid_claims()), nonce="nonce-1")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_wrong_audience() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["aud"] = "someone-else"
    with pytest.raises(OidcError):
        await client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_wrong_issuer() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["iss"] = "https://evil.example.com"
    with pytest.raises(OidcError):
        await client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


@pytest.mark.asyncio
async def test_verify_id_token_rejects_expired_token() -> None:
    private, public = rsa_keypair()
    client = make_client()
    client._jwks = StaticJwks(public)  # type: ignore[attr-defined]
    claims = valid_claims()
    claims["exp"] = int(time.time()) - 10
    with pytest.raises(OidcError):
        await client._verify_id_token(sign_token(private, claims), nonce="nonce-1")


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


def public_jwk(public_key: object, kid: str = "test-key-1") -> dict[str, object]:
    document = json.loads(RSAAlgorithm.to_jwk(public_key))
    document["kid"] = kid
    document["use"] = "sig"
    document["alg"] = "RS256"
    return document


def jwks_response(document: dict[str, object], *, gzip_encode: bool = False) -> httpx.Response:
    body = json.dumps(document).encode()
    headers = {"content-type": "application/json"}
    if gzip_encode:
        body = gzip.compress(body)
        headers["content-encoding"] = "gzip"
    return httpx.Response(200, content=body, headers=headers)


@pytest.mark.asyncio
async def test_jwks_fetch_decodes_gzip_compressed_response() -> None:
    """Regression test: provider edges may answer gzip, which urllib cannot decode."""
    _private, public = rsa_keypair()
    document = {"keys": [public_jwk(public)]}
    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(
            lambda request: jwks_response(document, gzip_encode=True)
        ),
    )
    key = await jwks.get_signing_key("test-key-1")
    assert key.key_id == "test-key-1"


@pytest.mark.asyncio
async def test_jwks_caches_within_ttl() -> None:
    _private, public = rsa_keypair()
    document = {"keys": [public_jwk(public)]}
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return jwks_response(document)

    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(handler),
    )
    await jwks.get_signing_key("test-key-1")
    await jwks.get_signing_key("test-key-1")
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_jwks_refreshes_once_for_unknown_key_id() -> None:
    """Key rotation is the normal reason a presented key is not yet cached."""
    _private, public = rsa_keypair()
    rotated = {"keys": [public_jwk(public)]}
    stale = {"keys": [public_jwk(public, kid="old-key")]}
    answers = [stale, rotated]

    def handler(request: httpx.Request) -> httpx.Response:
        return jwks_response(answers.pop(0) if answers else rotated)

    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(handler),
    )
    key = await jwks.get_signing_key("test-key-1")
    assert key.key_id == "test-key-1"


@pytest.mark.asyncio
async def test_jwks_rejects_key_absent_after_refresh() -> None:
    _private, public = rsa_keypair()
    document = {"keys": [public_jwk(public, kid="other-key")]}
    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(lambda request: jwks_response(document)),
    )
    with pytest.raises(OidcError):
        await jwks.get_signing_key("test-key-1")


@pytest.mark.asyncio
async def test_jwks_rejects_non_json_response() -> None:
    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"<html>error</html>")
        ),
    )
    with pytest.raises(OidcError):
        await jwks.get_signing_key("any")


@pytest.mark.asyncio
async def test_jwks_rejects_http_error_status() -> None:
    jwks = HttpJwks(
        "https://provider.example.com/jwks.json",
        http_transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    with pytest.raises(OidcError):
        await jwks.get_signing_key("any")
