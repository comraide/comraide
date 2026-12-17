import time
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy.sql.expression import select

from journal_bot.admin_security import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    dump_session,
    verify_password,
)
from journal_bot.persistence import AdminRow
from journal_bot.web.deps import AdminDep, StateDep
from journal_bot.web.schemas import AdminOut, LoginRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])

_THROTTLE_WINDOW_SECONDS = 60.0
_THROTTLE_MAX_ATTEMPTS = 5
_THROTTLE_RETENTION = 600.0


@dataclass(slots=True)
class LoginThrottle:
    attempts: dict[str, list[float]] = field(default_factory=dict)

    def is_blocked(self, key: str, now: float) -> bool:
        recent = self._recent(key, now)
        return len(recent) >= _THROTTLE_MAX_ATTEMPTS

    def record_failure(self, key: str, now: float) -> None:
        recent = self._recent(key, now)
        recent.append(now)
        self.attempts[key] = recent

    def clear(self, key: str) -> None:
        self.attempts.pop(key, None)

    def prune(self, now: float) -> None:
        stale = [
            key
            for key, timestamps in self.attempts.items()
            if not timestamps or now - timestamps[-1] > _THROTTLE_RETENTION
        ]
        for key in stale:
            del self.attempts[key]

    def _recent(self, key: str, now: float) -> list[float]:
        return [
            timestamp
            for timestamp in self.attempts.get(key, [])
            if now - timestamp < _THROTTLE_WINDOW_SECONDS
        ]


def get_throttle(request: Request) -> LoginThrottle:
    throttle = request.app.state.login_throttle
    if not isinstance(throttle, LoginThrottle):
        raise RuntimeError("login throttle is not configured")
    return throttle


def _throttle_key(request: Request, email: str) -> str:
    client = request.client.host if request.client else "unknown"
    return f"{client}|{email}"


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    state: StateDep,
) -> AdminOut:
    email = payload.email.strip().lower()
    throttle = get_throttle(request)
    now = time.monotonic()
    throttle.prune(now)
    key = _throttle_key(request, email)
    if throttle.is_blocked(key, now):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many login attempts; try again later",
        )

    async with state.session_factory() as session:
        rows = await session.execute(select(AdminRow).where(AdminRow.email == email))
        admin = rows.scalar_one_or_none()

    if admin is None or not verify_password(admin.password_hash, payload.password):
        throttle.record_failure(key, now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid email or password",
        )

    throttle.clear(key)
    response.set_cookie(
        SESSION_COOKIE_NAME,
        dump_session(state.serializer, admin.id),
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=state.cookie_secure,
    )
    return AdminOut(id=admin.id, email=admin.email, created_at=admin.created_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, admin: AdminDep) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, httponly=True, samesite="lax")


@router.get("/me")
async def me(admin: AdminDep) -> AdminOut:
    return AdminOut(id=admin.id, email=admin.email, created_at=admin.created_at)
