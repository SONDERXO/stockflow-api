import hashlib
import hmac

from fastapi import HTTPException, Request
from sqlalchemy import text
from sqlalchemy.engine import Engine

from config import JWT_SECRET_KEY

WINDOW_SECONDS = 300
LOGIN_PER_ACCOUNT = 5
LOGIN_PER_ADDRESS = 30
REGISTRATIONS_PER_ADDRESS = 5

RESERVE_ATTEMPT = text("""
    INSERT INTO auth_rate_limits (bucket, attempts, expires_at)
    VALUES (:bucket, 1, CURRENT_TIMESTAMP + make_interval(secs => :seconds))
    ON CONFLICT (bucket) DO UPDATE SET
        attempts = CASE
            WHEN auth_rate_limits.expires_at <= CURRENT_TIMESTAMP THEN 1
            ELSE auth_rate_limits.attempts + 1
        END,
        expires_at = CASE
            WHEN auth_rate_limits.expires_at <= CURRENT_TIMESTAMP THEN EXCLUDED.expires_at
            ELSE auth_rate_limits.expires_at
        END
    WHERE auth_rate_limits.expires_at <= CURRENT_TIMESTAMP
        OR auth_rate_limits.attempts < :limit
    RETURNING attempts
""")


def client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def limit_auth_attempt(database: Engine, *rules: tuple[str, str, int]) -> None:
    with database.begin() as connection:
        for scope, identifier, limit in rules:
            bucket = hmac.new(
                JWT_SECRET_KEY.encode(), f"{scope}:{identifier}".encode(), hashlib.sha256
            ).hexdigest()
            attempt = connection.execute(
                RESERVE_ATTEMPT,
                {"bucket": bucket, "seconds": WINDOW_SECONDS, "limit": limit},
            ).scalar_one_or_none()
            if attempt is None:
                break
        else:
            return

    raise HTTPException(
        status_code=429,
        detail="Too many authentication attempts",
        headers={"Retry-After": str(WINDOW_SECONDS)},
    )
