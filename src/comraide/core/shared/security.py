import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "comraide_admin_session"
USER_SESSION_COOKIE_NAME = "comraide_user_session"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_SIGNER_SALT = "comraide-admin-session-v1"
_USER_SIGNER_SALT = "comraide-user-session-v1"
_OIDC_FLOW_SALT = "comraide-oidc-flow-v1"

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except VerifyMismatchError, VerificationError:
        return False


def generate_session_secret() -> str:
    return secrets.token_urlsafe(32)


def make_session_serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret, salt=_SIGNER_SALT)


def dump_session(serializer: URLSafeTimedSerializer, admin_id: int) -> str:
    return serializer.dumps({"admin_id": admin_id})


def load_session(serializer: URLSafeTimedSerializer, value: str) -> int | None:
    try:
        payload = serializer.loads(value, max_age=SESSION_MAX_AGE_SECONDS)
    except BadSignature, SignatureExpired:
        return None
    if not isinstance(payload, dict):
        return None
    admin_id = payload.get("admin_id")
    if not isinstance(admin_id, int) or admin_id <= 0:
        return None
    return admin_id


def make_user_session_serializer(secret: str) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(secret_key=secret, salt=_USER_SIGNER_SALT)


def dump_user_session(serializer: URLSafeTimedSerializer, user_id: int) -> str:
    return serializer.dumps({"user_id": user_id})


def load_user_session(serializer: URLSafeTimedSerializer, value: str) -> int | None:
    try:
        payload = serializer.loads(value, max_age=SESSION_MAX_AGE_SECONDS)
    except BadSignature, SignatureExpired:
        return None
    if not isinstance(payload, dict):
        return None
    user_id = payload.get("user_id")
    if not isinstance(user_id, int) or user_id <= 0:
        return None
    return user_id


OIDC_FLOW_COOKIE_NAME = "comraide_oidc_flow"


def make_oidc_flow_serializer(secret: str) -> URLSafeTimedSerializer:
    """Signer for the short-lived cross-redirect sign-in flow state cookie.

    Deliberately distinct from the session salt so a session cookie can never
    pass as flow state or the reverse.
    """
    return URLSafeTimedSerializer(secret_key=secret, salt=_OIDC_FLOW_SALT)
