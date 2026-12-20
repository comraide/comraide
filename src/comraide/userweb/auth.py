"""Telegram sign-in endpoints: widget verification, user provisioning, sessions."""

from fastapi import APIRouter, HTTPException, Response, status

from comraide.core.domain.channels import ChannelType
from comraide.core.shared.i18n import normalize_language_code
from comraide.core.shared.security import (
    SESSION_MAX_AGE_SECONDS,
    USER_SESSION_COOKIE_NAME,
    dump_user_session,
)
from comraide.userweb.deps import StateDep, UserDep
from comraide.userweb.schemas import TelegramLoginRequest, UserOut
from comraide.userweb.telegram_login import verify_telegram_login

router = APIRouter(prefix="/api/auth", tags=["user-auth"])


@router.get("/config")
async def public_config(state: StateDep) -> dict[str, str | None]:
    return {"bot_username": state.bot_username}


@router.post("/telegram")
async def sign_in_with_telegram(
    payload: TelegramLoginRequest,
    response: Response,
    state: StateDep,
) -> UserOut:
    if not verify_telegram_login(payload.verification_payload(), bot_token=state.bot_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid telegram authentication",
        )
    if state.allowed_user_ids and payload.id not in state.allowed_user_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="this account is not allowed on this deployment",
        )

    async with state.uow_factory() as uow:
        await uow.users.upsert_identity(
            user_id=payload.id,
            username=payload.username,
            first_name=payload.first_name,
            last_name=payload.last_name,
        )
        # First sign-in provisions the user with both channels at once; for a
        # returning bot user only the missing web channel appears. Both writes
        # are idempotent, so repeat sign-ins converge to the same state.
        await uow.channels.ensure(
            user_id=payload.id,
            channel_type=ChannelType.TELEGRAM.value,
            external_id=payload.id,
        )
        await uow.channels.ensure(
            user_id=payload.id,
            channel_type=ChannelType.WEB.value,
            external_id=None,
        )
        await uow.commit()
        stored_language = await uow.users.stored_language(user_id=payload.id)

    response.set_cookie(
        USER_SESSION_COOKIE_NAME,
        dump_user_session(state.serializer, payload.id),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=state.cookie_secure,
    )
    return UserOut(
        id=payload.id,
        username=payload.username,
        first_name=payload.first_name,
        last_name=payload.last_name,
        locale=normalize_language_code(stored_language),
    )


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
