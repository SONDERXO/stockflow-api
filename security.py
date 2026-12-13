from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text

from accounts import lock_account_sessions
from config import JWT_ACCESS_TOKEN_EXPIRE_MINUTES, JWT_ALGORITHM, JWT_SECRET_KEY
from database import engine
from schemas import CurrentUser

bearer = HTTPBearer(auto_error=False, bearerFormat="JWT")
JWT_ISSUER = "stockflow"
JWT_AUDIENCE = "stockflow-api"


@dataclass(frozen=True)
class AuthenticatedSession:
    user: CurrentUser
    id: UUID


def create_access_token(user_id: int, verified_hash: str) -> str | None:
    now = datetime.now(timezone.utc)
    expiration = now + timedelta(minutes=JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    session_id = uuid4()
    token = jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": expiration,
            "jti": str(session_id),
            "iss": JWT_ISSUER,
            "aud": JWT_AUDIENCE,
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    with engine.begin() as connection:
        lock_account_sessions(connection, user_id)
        account_id = connection.execute(
            text("""
                SELECT id FROM users
                WHERE id = :user_id AND password_hash = :verified_hash
            """),
            {"user_id": user_id, "verified_hash": verified_hash},
        ).scalar_one_or_none()
        if account_id is None:
            return None
        connection.execute(
            text("""
                INSERT INTO auth_sessions (id, user_id, expires_at)
                VALUES (:session, :user_id, :expiration)
            """),
            {"session": session_id, "user_id": user_id, "expiration": expiration},
        )
    return token


def verify_access_token(token: str) -> tuple[int, UUID]:
    payload = jwt.decode(
        token,
        JWT_SECRET_KEY,
        algorithms=[JWT_ALGORITHM],
        issuer=JWT_ISSUER,
        audience=JWT_AUDIENCE,
        options={"require": ["sub", "iat", "exp", "jti", "iss", "aud"]},
    )
    try:
        user_id = int(payload["sub"])
        session_id = UUID(payload["jti"])
    except ValueError as exc:
        raise jwt.InvalidTokenError("Invalid token identity") from exc
    if not 0 < user_id <= 2**63 - 1:
        raise jwt.InvalidTokenError("Invalid token subject")
    return user_id, session_id


def get_current_session(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthenticatedSession:
    unauthorized = HTTPException(
        status_code=401,
        detail="Valid authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized

    try:
        user_id, session_id = verify_access_token(credentials.credentials)
    except jwt.InvalidTokenError:
        raise unauthorized from None

    with engine.connect() as connection:
        user = connection.execute(
            text("""
                SELECT users.id, users.email, users.role
                FROM auth_sessions
                JOIN users ON users.id = auth_sessions.user_id
                WHERE auth_sessions.id = :session AND users.id = :user_id
                    AND auth_sessions.expires_at > CURRENT_TIMESTAMP
            """),
            {"session": session_id, "user_id": user_id},
        ).mappings().one_or_none()

    if user is None:
        raise unauthorized
    return AuthenticatedSession(CurrentUser(**user), session_id)


def get_current_user(
    session: Annotated[AuthenticatedSession, Depends(get_current_session)],
) -> CurrentUser:
    return session.user


def require_admin(user: Annotated[CurrentUser, Depends(get_current_user)]) -> None:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator access required")
