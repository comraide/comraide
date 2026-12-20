"""External sign-in endpoints: the OIDC redirect flow, provisioning, sessions.

Sign-in is delegated to external identity providers through the standard
OpenID Connect authorization-code flow with PKCE: ``start`` redirects the
browser to the provider, and ``callback`` verifies the returning code
server-side before provisioning the user and issuing the session. The flow is
provider-generic; Telegram is the first configured provider.
"""

import logging

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, SignatureExpired

from comraide.core.domain.channels import ChannelType
from comraide.core.shared.i18n import normalize_language_code
from comraide.core.shared.security import (
    OIDC_FLOW_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    USER_SESSION_COOKIE_NAME,
    dump_user_session,
)
from comraide.userweb.deps import StateDep, UserDep, UserWebState
from comraide.userweb.oidc import (
    FLOW_TTL_SECONDS,
    ExternalIdentity,
    OidcClient,
    OidcError,
    authorization_url,
    generate_flow_material,
    pkce_challenge,
)
from comraide.userweb.schemas import UserOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["user-auth"])


def _provider_client(state: UserWebState, provider: str) -> OidcClient:
    client = state.oidc_clients.get(provider)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="unknown sign-in provider",
        )
    return client


def _public_base(request: Request, state: UserWebState) -> str:
    """The externally visible origin of this application.

    TLS terminates at the reverse proxy in deployment, so the scheme the
    application sees is not the public one; the configured public origin wins.
    The request-derived fallback covers development, where the vite dev proxy
    forwards the browser's host unchanged.
    """
    if state.public_origin is not None:
        return state.public_origin.rstrip("/")
    return str(request.base_url).rstrip("/")


def _error_redirect(request: Request, state: UserWebState, error: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"{_public_base(request, state)}/?auth_error={error}",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )


@router.get("/{provider}/start")
async def start_sign_in(provider: str, request: Request, state: StateDep) -> RedirectResponse:
    client = _provider_client(state, provider)
    base = _public_base(request, state)
    redirect_uri = f"{base}/api/auth/{provider}/callback"
    flow_state, nonce, code_verifier = generate_flow_material()
    target = authorization_url(
        client.provider,
        redirect_uri=redirect_uri,
        state=flow_state,
        nonce=nonce,
        code_challenge=pkce_challenge(code_verifier),
    )
    response = RedirectResponse(url=target, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    response.set_cookie(
        OIDC_FLOW_COOKIE_NAME,
        state.flow_serializer.dumps(
            {"state": flow_state, "nonce": nonce, "verifier": code_verifier, "provider": provider}
        ),
        max_age=FLOW_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=state.cookie_secure,
    )
    return response


def _load_flow_state(
    request: Request, state: UserWebState, provider: str
) -> dict[str, str] | None:
    cookie = request.cookies.get(OIDC_FLOW_COOKIE_NAME)
    if cookie is None:
        return None
    try:
        payload = state.flow_serializer.loads(cookie, max_age=FLOW_TTL_SECONDS)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or payload.get("provider") != provider:
        return None
    state_value = payload.get("state")
    nonce = payload.get("nonce")
    verifier = payload.get("verifier")
    if not (
        isinstance(state_value, str)
        and isinstance(nonce, str)
        and isinstance(verifier, str)
    ):
        return None
    return {"state": state_value, "nonce": nonce, "verifier": verifier}


async def _provision_identity(state: UserWebState, identity: ExternalIdentity) -> None:
    """Upsert the user and both channels exactly like the bot does."""
    user_id = identity.user_external_id
    async with state.uow_factory() as uow:
        await uow.users.upsert_identity(
            user_id=user_id,
            username=identity.username,
            first_name=identity.first_name,
            last_name=identity.last_name,
        )
        # First sign-in provisions the user with both channels at once; for a
        # returning bot user only the missing web channel appears. Both writes
        # are idempotent, so repeat sign-ins converge to the same state.
        await uow.channels.ensure(
            user_id=user_id,
            channel_type=ChannelType.TELEGRAM.value,
            external_id=user_id,
        )
        await uow.channels.ensure(
            user_id=user_id,
            channel_type=ChannelType.WEB.value,
            external_id=None,
        )
        await uow.commit()


@router.get("/{provider}/callback")
async def sign_in_callback(
    provider: str,
    request: Request,
    state: StateDep,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    client = _provider_client(state, provider)
    # The flow cookie is single-use: whatever happens next, a replayed browser
    # back-navigation can never complete a second exchange with the same state.
    flow = _load_flow_state(request, state, provider)

    def finish(response: RedirectResponse) -> RedirectResponse:
        response.delete_cookie(OIDC_FLOW_COOKIE_NAME, httponly=True, samesite="lax")
        return response

    if error is not None:
        logger.info("sign-in denied at the provider for %s: %s", provider, error)
        return finish(_error_redirect(request, state, "signin_failed"))
    if flow is None or code is None:
        return finish(_error_redirect(request, state, "signin_failed"))
    returned_state = request.query_params.get("state")
    if returned_state is None or returned_state != flow["state"]:
        logger.warning("sign-in state mismatch for provider %s", provider)
        return finish(_error_redirect(request, state, "signin_failed"))

    base = _public_base(request, state)
    redirect_uri = f"{base}/api/auth/{provider}/callback"
    try:
        identity = await client.exchange_and_verify(
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=flow["verifier"],
            nonce=flow["nonce"],
        )
    except OidcError as exc:
        logger.warning("sign-in exchange failed for %s: %s", provider, exc)
        return finish(_error_redirect(request, state, "signin_failed"))

    if state.allowed_user_ids and identity.user_external_id not in state.allowed_user_ids:
        return finish(_error_redirect(request, state, "access_denied"))

    await _provision_identity(state, identity)

    response = RedirectResponse(
        url=f"{base}/",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
    )
    response.set_cookie(
        USER_SESSION_COOKIE_NAME,
        dump_user_session(state.serializer, identity.user_external_id),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=state.cookie_secure,
    )
    return finish(response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, user_id: UserDep) -> None:
    response.delete_cookie(USER_SESSION_COOKIE_NAME, httponly=True, samesite="lax")


@router.get("/me")
async def me(user_id: UserDep, state: StateDep) -> UserOut:
    async with state.uow_factory() as uow:
        summary = await uow.reporting.user_summary(user_id=user_id)
    if summary is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    return UserOut(
        id=user_id,
        username=summary.username,
        first_name=summary.first_name,
        last_name=summary.last_name,
        locale=normalize_language_code(summary.language_code),
    )
