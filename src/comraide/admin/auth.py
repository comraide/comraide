import time
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request, Response, status

from comraide.admin.deps import AdminDep, StateDep
from comraide.admin.schemas import AdminOut, LoginRequest
from comraide.core.shared.security import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    dump_session,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

_THROTTLE_WINDOW_SECONDS = 60.0
_THROTTLE_MAX_ATTEMPTS = 5
_THROTTLE_RETENTION = 600.0
# The IP-independent per-email dimension bounds credential guessing against one
# known account even when the attacker rotates source addresses (and is the
# only effective dimension behind a reverse proxy, where every direct peer is
# the proxy itself).
_THROTTLE_EMAIL_WINDOW_SECONDS = 3600.0
_THROTTLE_EMAIL_MAX_ATTEMPTS = 20
# Verification must run even when the email is unknown: skipping it answers
# measurably faster and enumerates valid admin emails. Any valid argon2id hash
# works as the dummy; the password behind it does not exist.
_DUMMY_PASSWORD_HASH = hash_password("timing-oracle-dummy")


@dataclass(slots=True)
class LoginThrottle:
    attempts: dict[str, list[float]] = field(default_factory=dict)

    def is_blocked(self, key: str, now: float) -> bool:
        window, limit = self._policy(key)
        recent = self._recent(key, now, window)
        return len(recent) >= limit

    def record_failure(self, key: str, now: float) -> None:
        window, _ = self._policy(key)
        recent = self._recent(key, now, window)
        recent.append(now)
        self.attempts[key] = recent

    def clear(self, key: str) -> None:
        self.attempts.pop(key, None)

    def prune(self, now: float) -> None:
        stale = [
            key
            for key, timestamps in self.attempts.items()
            if not timestamps
            or now - timestamps[-1] > max(self._policy(key)[0], _THROTTLE_RETENTION)
        ]
        for key in stale:
            del self.attempts[key]

    def _recent(self, key: str, now: float, window: float) -> list[float]:
        return [
            timestamp
            for timestamp in self.attempts.get(key, [])
            if now - timestamp < window
        ]

    @staticmethod
    def _policy(key: str) -> tuple[float, int]:
        if key.startswith("email|"):
            return _THROTTLE_EMAIL_WINDOW_SECONDS, _THROTTLE_EMAIL_MAX_ATTEMPTS
        return _THROTTLE_WINDOW_SECONDS, _THROTTLE_MAX_ATTEMPTS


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
    email_key = f"email|{email}"
    if throttle.is_blocked(key, now) or throttle.is_blocked(email_key, now):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="too many login attempts; try again later",
        )

    async with state.uow_factory() as uow:
        found = await uow.admins.get_admin_by_email(email)

    password_hash = found[1] if found is not None else _DUMMY_PASSWORD_HASH
    if not verify_password(password_hash, payload.password) or found is None:
        throttle.record_failure(key, now)
        throttle.record_failure(email_key, now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid email or password",
        )

    throttle.clear(key)
    throttle.clear(email_key)
    admin = found[0]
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
