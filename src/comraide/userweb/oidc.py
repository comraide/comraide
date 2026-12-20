"""Provider-generic OpenID Connect sign-in machinery.

The user-facing interface delegates sign-in to external identity providers
through the standard authorization-code flow with PKCE: the backend redirects
the browser to the provider, the provider redirects back with a code, and the
backend exchanges it server-side for an id token verified against the
provider's JWKS. Providers differ only in endpoints, scopes and claim mapping,
so additional sign-in sources (for example Google) plug in as new entries in
the provider registry without touching the flow itself.
"""

import base64
import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWK

type ClaimsMapper = Callable[[dict[str, object]], ExternalIdentity]

TOKEN_REQUEST_TIMEOUT_SECONDS = 10.0
JWKS_CACHE_SECONDS = 300.0
FLOW_TTL_SECONDS = 600


class OidcError(Exception):
    """Any failure of the sign-in flow, surfaced to the user as a generic failure."""


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    """Normalized identity claims of one verified provider sign-in."""

    provider: str
    user_external_id: int
    username: str | None
    first_name: str | None
    last_name: str | None


@dataclass(frozen=True, slots=True)
class AuthProvider:
    """One configured external sign-in provider."""

    key: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    client_id: str
    client_secret: str
    scope: str
    id_token_algorithms: tuple[str, ...]


class HttpJwks:
    """Async JWKS fetch-and-cache against one provider's key endpoint.

    Fetches through httpx rather than pyjwt's urllib-based PyJWKClient: the
    provider's edge may answer gzip-compressed, which urllib cannot decode,
    and urllib's blocking I/O does not belong inside async request handling.
    The cache expires so provider-dropped keys actually become invalid, and an
    unknown key id forces one refresh because key rotation is the normal
    reason a presented key is not yet cached.
    """

    def __init__(
        self,
        jwks_uri: str,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._uri = jwks_uri
        self._transport = http_transport
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0

    async def get_signing_key(self, key_id: str) -> PyJWK:
        if not self._keys or time.monotonic() - self._fetched_at > JWKS_CACHE_SECONDS:
            await self._refresh()
        key = self._keys.get(key_id)
        if key is None:
            await self._refresh()
            key = self._keys.get(key_id)
        if key is None:
            raise OidcError("signing key is not published by the provider")
        return key

    async def _refresh(self) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=TOKEN_REQUEST_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as http:
                response = await http.get(self._uri)
        except httpx.HTTPError as exc:
            raise OidcError("jwks endpoint unreachable") from exc
        if response.status_code != 200:
            raise OidcError(f"jwks endpoint answered status {response.status_code}")
        try:
            document = response.json()
        except ValueError as exc:
            raise OidcError("jwks endpoint returned malformed json") from exc
        entries = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(entries, list):
            raise OidcError("jwks document carries no keys")
        keys: dict[str, PyJWK] = {}
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("kid"), str):
                keys[entry["kid"]] = PyJWK(entry)
        if not keys:
            raise OidcError("jwks document carries no usable keys")
        self._keys = keys
        self._fetched_at = time.monotonic()


def generate_flow_material() -> tuple[str, str, str]:
    """Random state, nonce and PKCE verifier for one sign-in attempt."""
    return (
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(64),
    )


def pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorization_url(
    provider: AuthProvider,
    *,
    redirect_uri: str,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    query = urlencode(
        {
            "client_id": provider.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": provider.scope,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{provider.authorization_endpoint}?{query}"


def map_telegram_claims(claims: dict[str, object]) -> ExternalIdentity:
    """Extract the normalized identity from a verified Telegram id token.

    The numeric Telegram account id lives in the ``id`` claim of the profile
    scope; ``sub`` is an opaque provider subject string unsuitable as a key.
    Telegram documents the id as a JSON number but also sends it as a string
    in practice, so both shapes are accepted. Bots signing id tokens with
    EdDSA or ES256K receive no profile claims from Telegram at all — an
    upstream quirk no client can work around, since ``sub`` is a per-bot
    opaque identifier rather than the Telegram account id.
    """
    raw_id = claims.get("id")
    user_id: int | None = None
    if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
        user_id = raw_id
    elif isinstance(raw_id, str) and re.fullmatch(r"[1-9][0-9]*", raw_id):
        user_id = int(raw_id)
    if user_id is None:
        shape = "missing" if raw_id is None else f"malformed {type(raw_id).__name__}"
        raise OidcError(f"telegram id token user id is {shape}")
    first_name = claims.get("given_name")
    last_name = claims.get("family_name")
    username = claims.get("preferred_username")
    return ExternalIdentity(
        provider="telegram",
        user_external_id=user_id,
        username=username if isinstance(username, str) else None,
        first_name=first_name if isinstance(first_name, str) else None,
        last_name=last_name if isinstance(last_name, str) else None,
    )


class OidcClient(Protocol):
    """The exchange-and-verify seam the auth endpoints depend on."""

    provider: AuthProvider

    async def exchange_and_verify(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
    ) -> ExternalIdentity: ...


class LiveOidcClient:
    """Server-side authorization-code exchange with JWKS id-token verification."""

    def __init__(
        self,
        provider: AuthProvider,
        map_claims: ClaimsMapper,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider = provider
        self._jwks = HttpJwks(provider.jwks_uri, http_transport=http_transport)
        self._map_claims = map_claims
        self._http_transport = http_transport

    async def exchange_and_verify(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
    ) -> ExternalIdentity:
        provider = self.provider
        credentials = base64.b64encode(
            f"{provider.client_id}:{provider.client_secret}".encode()
        ).decode()
        try:
            async with httpx.AsyncClient(
                timeout=TOKEN_REQUEST_TIMEOUT_SECONDS,
                transport=self._http_transport,
            ) as http:
                response = await http.post(
                    provider.token_endpoint,
                    headers={
                        "content-type": "application/x-www-form-urlencoded",
                        "authorization": f"Basic {credentials}",
                    },
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": redirect_uri,
                        "client_id": provider.client_id,
                        "code_verifier": code_verifier,
                    },
                )
        except httpx.HTTPError as exc:
            raise OidcError("token endpoint unreachable") from exc
        if response.status_code != 200:
            raise OidcError(f"token exchange rejected with status {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OidcError("token endpoint returned malformed json") from exc
        id_token = payload.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise OidcError("token exchange response carries no id token")
        return await self._verify_id_token(id_token, nonce=nonce)

    async def _verify_id_token(self, id_token: str, *, nonce: str) -> ExternalIdentity:
        provider = self.provider
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OidcError("id token header is malformed") from exc
        key_id = header.get("kid")
        if not isinstance(key_id, str) or not key_id:
            raise OidcError("id token header carries no key id")
        signing_key = await self._jwks.get_signing_key(key_id)
        try:
            claims = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=list(provider.id_token_algorithms),
                issuer=provider.issuer,
                audience=provider.client_id,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise OidcError(f"id token verification failed: {type(exc).__name__}") from exc
        if claims.get("nonce") != nonce:
            raise OidcError("id token nonce mismatch")
        return self._map_claims(claims)


def telegram_provider(*, bot_token: str, client_secret: str) -> AuthProvider:
    """The Telegram sign-in provider configuration.

    Telegram's OIDC client id is the bot's numeric id, which is the first
    segment of the bot token; deriving it here makes a client-id mismatch
    impossible by construction. The ``telegram:bot_access`` scope lets the bot
    deliver reminders to users who signed up through the web interface first.
    """
    client_id = bot_token.split(":", 1)[0]
    return AuthProvider(
        key="telegram",
        issuer="https://oauth.telegram.org",
        authorization_endpoint="https://oauth.telegram.org/auth",
        token_endpoint="https://oauth.telegram.org/token",  # noqa: S106 - public URL, not a secret
        jwks_uri="https://oauth.telegram.org/.well-known/jwks.json",
        client_id=client_id,
        client_secret=client_secret,
        scope="openid profile telegram:bot_access",
        # BotFather offers exactly these signing algorithms (RS256 default) and
        # publishes matching keys in the JWKS; all are asymmetric, so pyjwt's
        # key-type binding rules out algorithm-confusion abuse of the list.
        id_token_algorithms=("RS256", "ES256", "ES256K", "EdDSA"),
    )
