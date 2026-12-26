from datetime import datetime, timedelta, timezone
from uuid import uuid4

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.config import get_settings


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return pwd_context.verify(password, password_hash)


def create_access_token(subject: str) -> str:
    settings = get_settings()
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode(
        {"sub": subject, "exp": expires, "jti": str(uuid4())},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def access_token_max_age() -> int:
    return get_settings().access_token_expire_minutes * 60


def decode_access_token(token: str) -> str:
    return decode_access_token_claims(token)["sub"]


def decode_access_token_claims(token: str) -> dict:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        subject = payload.get("sub")
        if not subject:
            raise ValueError("Token subject missing")
        jti = payload.get("jti")
        if not jti:
            raise ValueError("Token session missing")
        return {"sub": str(subject), "jti": str(jti), "exp": payload.get("exp")}
    except JWTError as exc:
        raise ValueError("Invalid access token") from exc
