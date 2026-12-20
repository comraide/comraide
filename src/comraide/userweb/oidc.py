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
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWKClient

type ClaimsMapper = Callable[[dict[str, object]], ExternalIdentity]

TOKEN_REQUEST_TIMEOUT_SECONDS = 10.0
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
    """
    user_id = claims.get("id")
    if not isinstance(user_id, int) or user_id <= 0:
        raise OidcError("telegram id token does not carry a valid numeric user id")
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
        self._jwks = PyJWKClient(provider.jwks_uri)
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
        return self._verify_id_token(id_token, nonce=nonce)

    def _verify_id_token(self, id_token: str, *, nonce: str) -> ExternalIdentity:
        provider = self.provider
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(id_token)
            claims = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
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
    )
