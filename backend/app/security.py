from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import User

bearer_scheme = HTTPBearer(auto_error=False)


class AuthException(HTTPException):
    def __init__(self, status_code: int, detail: str, code: str):
        super().__init__(status_code=status_code, detail={"message": detail, "code": code})


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=10)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(
    user: User,
    expires_delta: timedelta | None = None,
) -> tuple[str, datetime]:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.access_token_expire_minutes))
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "role": user.role,
        "name": user.full_name,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    token = jwt.encode(payload, settings.auth_secret_key, algorithm="HS256")
    return token, expire


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    try:
        return jwt.decode(token, settings.auth_secret_key, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise AuthException(
            status.HTTP_401_UNAUTHORIZED,
            "Your session has expired. Please sign in again.",
            "TOKEN_EXPIRED",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise AuthException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid authentication token.",
            "TOKEN_INVALID",
        ) from exc


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    if credentials is None or not credentials.credentials:
        raise AuthException(
            status.HTTP_401_UNAUTHORIZED,
            "Authentication required. Please sign in.",
            "NOT_AUTHENTICATED",
        )
    payload = decode_access_token(credentials.credentials)
    sub = payload.get("sub")
    if not sub:
        raise AuthException(status.HTTP_401_UNAUTHORIZED, "Invalid token subject.", "TOKEN_INVALID")
    user = db.scalar(select(User).where(User.id == int(sub)))
    if user is None or not user.is_active:
        raise AuthException(
            status.HTTP_401_UNAUTHORIZED,
            "Account not found or inactive.",
            "USER_INACTIVE",
        )
    return user


def require_admin(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "message": "Admin role is required to perform this action.",
                "code": "FORBIDDEN_ADMIN_REQUIRED",
            },
        )
    return current_user



def require_analyst(current_user: Annotated[User, Depends(get_current_user)]) -> User:
    """Allow Admin and Analyst roles to perform operational actions."""
    if current_user.role not in {"admin", "analyst"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "message": "Analyst or Admin role is required to perform this action.",
                "code": "FORBIDDEN_ANALYST_REQUIRED",
            },
        )
    return current_user
