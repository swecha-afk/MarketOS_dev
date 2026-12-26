import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request, Response, status

from app.config import get_settings
from app.security import access_token_max_age


ACCESS_COOKIE_NAME = "marketos_access_token"
CSRF_COOKIE_NAME = "marketos_csrf_token"
CSRF_HEADER_NAME = "X-MarketOS-CSRF-Token"


def _sign_csrf_nonce(nonce: str) -> str:
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, nonce.encode("ascii"), hashlib.sha256).hexdigest()


def _new_csrf_token() -> str:
    nonce = secrets.token_urlsafe(32)
    return f"{nonce}.{_sign_csrf_nonce(nonce)}"


def _is_valid_csrf_token(token: str) -> bool:
    try:
        nonce, signature = token.rsplit(".", 1)
        nonce_bytes = nonce.encode("ascii")
        signature_bytes = signature.encode("ascii")
    except (UnicodeEncodeError, ValueError):
        return False
    if not nonce_bytes or len(signature_bytes) != 64:
        return False
    expected_signature = _sign_csrf_nonce(nonce).encode("ascii")
    return hmac.compare_digest(signature_bytes, expected_signature)


def _constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def issue_csrf_token(request: Request, response: Response) -> str:
    token = request.cookies.get(CSRF_COOKIE_NAME)
    if token and _is_valid_csrf_token(token):
        return token

    token = _new_csrf_token()
    settings = get_settings()
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        max_age=access_token_max_age(),
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )
    return token


def clear_csrf_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=CSRF_COOKIE_NAME,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


def require_cookie_csrf(request: Request) -> None:
    if ACCESS_COOKIE_NAME not in request.cookies:
        return

    cookie_token = request.cookies.get(CSRF_COOKIE_NAME, "")
    header_token = request.headers.get(CSRF_HEADER_NAME, "")
    if (
        not cookie_token
        or not header_token
        or not _constant_time_equal(cookie_token, header_token)
        or not _is_valid_csrf_token(cookie_token)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token",
        )
