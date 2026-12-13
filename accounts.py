import argparse
from getpass import getpass

from pwdlib import PasswordHash
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from database import engine
from schemas import UserCreate

password_hash = PasswordHash.recommended()


def create_account(database: Engine, user: UserCreate, role: str = "viewer"):
    hashed_password = password_hash.hash(user.password)
    with database.begin() as connection:
        return connection.execute(
            text("""
                INSERT INTO users (email, password_hash, role)
                VALUES (:email, :password_hash, :role)
                ON CONFLICT (email) DO NOTHING
                RETURNING id, email
            """),
            {"email": user.email, "password_hash": hashed_password, "role": role},
        ).mappings().one_or_none()


def lock_account_sessions(connection: Connection, user_id: int) -> None:
    # Account locks use negative keys to stay separate from the migration lock.
    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": -user_id})


def reset_account_password(database: Engine, user: UserCreate) -> bool:
    hashed_password = password_hash.hash(user.password)
    with database.begin() as connection:
        user_id = connection.execute(
            text("SELECT id FROM users WHERE email = :email"), {"email": user.email}
        ).scalar_one_or_none()
        if user_id is None:
            return False
        lock_account_sessions(connection, user_id)
        updated = connection.execute(
            text("UPDATE users SET password_hash = :password_hash WHERE id = :user_id"),
            {"user_id": user_id, "password_hash": hashed_password},
        )
        if updated.rowcount == 0:
            return False
        connection.execute(
            text("DELETE FROM auth_sessions WHERE user_id = :user_id"), {"user_id": user_id}
        )
    return True


def prune_expired_auth(database: Engine) -> tuple[int, int]:
    with database.begin() as connection:
        sessions = connection.execute(
            text("DELETE FROM auth_sessions WHERE expires_at <= CURRENT_TIMESTAMP")
        ).rowcount
        buckets = connection.execute(
            text("DELETE FROM auth_rate_limits WHERE expires_at <= CURRENT_TIMESTAMP")
        ).rowcount
    return sessions, buckets


def main():
    parser = argparse.ArgumentParser(description="Manage StockFlow accounts")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Create an account with a prompted password")
    create.add_argument("email")
    create.add_argument("--role", choices=["viewer", "admin"], default="viewer")
    revoke = commands.add_parser("revoke", help="Sign an account out on every device")
    revoke.add_argument("email")
    reset = commands.add_parser("reset-password", help="Replace a password and revoke all sessions")
    reset.add_argument("email")
    commands.add_parser("prune", help="Remove expired sessions and rate-limit counters")
    args = parser.parse_args()

    if args.command == "prune":
        sessions, buckets = prune_expired_auth(engine)
        print(f"Removed {sessions} expired sessions and {buckets} expired counters")
        return

    if args.command == "revoke":
        with engine.begin() as connection:
            result = connection.execute(text("""
                DELETE FROM auth_sessions
                USING users
                WHERE auth_sessions.user_id = users.id AND users.email = :email
            """), {"email": args.email})
        print(f"Revoked {result.rowcount} sessions")
        return

    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        parser.error("Passwords do not match")
    try:
        user = UserCreate(email=args.email, password=password)
    except ValueError:
        parser.error("Enter a valid email and a password between 15 and 128 characters")

    if args.command == "reset-password":
        if not reset_account_password(engine, user):
            parser.error("Account not found")
        print(f"Reset password and revoked all sessions for {user.email}")
        return

    if create_account(engine, user, args.role) is None:
        parser.error("This account already exists")
    print(f"Created {args.role} account for {user.email}")


if __name__ == "__main__":
    main()
