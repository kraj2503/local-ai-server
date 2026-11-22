import base64
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request, status

from app.core.config import get_settings

COOKIE_NAME = "local_ai_pwa_session"


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def create_session_token() -> tuple[str, int]:
    settings = get_settings()

    if settings.pwa_session_secret is None:
        raise HTTPException(
            status_code=503,
            detail="PWA session authentication is not configured.",
        )

    secret = settings.pwa_session_secret.get_secret_value().encode()

    if len(secret) < 32:
        raise HTTPException(
            status_code=503,
            detail="PWA session secret must contain at least 32 characters.",
        )

    expires_at = int(time.time()) + settings.pwa_session_ttl_seconds
    payload = f"{expires_at}:{secrets.token_urlsafe(16)}".encode()

    signature = hmac.new(secret, payload, hashlib.sha256).digest()
    token = f"{_b64encode(payload)}.{_b64encode(signature)}"

    return token, settings.pwa_session_ttl_seconds


def verify_session_token(token: str | None) -> bool:
    settings = get_settings()

    if not token or settings.pwa_session_secret is None:
        return False

    secret = settings.pwa_session_secret.get_secret_value().encode()

    if len(secret) < 32:
        return False

    try:
        encoded_payload, encoded_signature = token.split(".", 1)
        payload = _b64decode(encoded_payload)
        supplied_signature = _b64decode(encoded_signature)

        expected_signature = hmac.new(
            secret,
            payload,
            hashlib.sha256,
        ).digest()

        if not hmac.compare_digest(supplied_signature, expected_signature):
            return False

        expires_at = int(payload.split(b":", 1)[0])
        return int(time.time()) < expires_at

    except (ValueError, TypeError):
        return False


async def require_pwa_session(request: Request) -> None:
    token = request.cookies.get(COOKIE_NAME)

    if not verify_session_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="PWA session expired or invalid. Please pair again.",
        )


def verify_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")

    if not origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing request origin.",
        )

    settings = get_settings()
    expected_origin = settings.pwa_allowed_origin or str(request.base_url).rstrip("/")

    if not hmac.compare_digest(origin.rstrip("/"), expected_origin.rstrip("/")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-origin request rejected.",
        )
