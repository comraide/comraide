import secrets

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE_NAME = "comraide_admin_session"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_SIGNER_SALT = "comraide-admin-session-v1"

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
