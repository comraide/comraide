from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.admin_security import SESSION_COOKIE_NAME, load_session
from journal_bot.persistence import AdminRow


@dataclass(frozen=True, slots=True)
class WebState:
    session_factory: async_sessionmaker[AsyncSession]
    serializer: URLSafeTimedSerializer
    cookie_secure: bool


def get_state(request: Request) -> WebState:
    state = request.app.state.web
    if not isinstance(state, WebState):
        raise RuntimeError("web state is not configured")
    return state


StateDep = Annotated[WebState, Depends(get_state)]


async def require_admin(
    request: Request,
    state: StateDep,
) -> AdminRow:
    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    admin_id = load_session(state.serializer, cookie)
    if admin_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    async with state.session_factory() as session:
        admin = await session.get(AdminRow, admin_id)
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    return admin


AdminDep = Annotated[AdminRow, Depends(require_admin)]
