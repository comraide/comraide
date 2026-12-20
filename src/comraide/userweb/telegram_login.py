"""Verification of Telegram Login Widget authentication payloads.

The widget signs the authentication fields with the bot token: the data-check
string joins every field except the hash alphabetically as key=value lines,
and the secret key is the SHA-256 digest of the token itself. Verification is
a pure function so the interface layer can test it without any adapter.
"""

import hashlib
import hmac
import time

MAX_AUTH_AGE_SECONDS = 24 * 60 * 60


def verify_telegram_login(data: dict[str, str], *, bot_token: str, now: int | None = None) -> bool:
    """Validate the widget payload signature and the authentication freshness."""
    received_hash = data.get("hash")
    if not received_hash:
        return False
    auth_date = data.get("auth_date")
    if auth_date is None or not auth_date.isdigit():
        return False
    moment = int(time.time() if now is None else now)
    if abs(moment - int(auth_date)) > MAX_AUTH_AGE_SECONDS:
        return False
    check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(data.items()) if key != "hash"
    )
    secret = hashlib.sha256(bot_token.encode()).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, received_hash)
