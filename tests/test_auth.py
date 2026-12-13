from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import text

from accounts import reset_account_password
from config import JWT_ALGORITHM, JWT_SECRET_KEY
from routes import auth
from schemas import UserCreate
from security import JWT_AUDIENCE, JWT_ISSUER, create_access_token, verify_access_token


def test_issued_token_round_trips(account, db):
    user, _ = account("session@example.com")
    with db.connect() as connection:
        credential = connection.execute(
            text("SELECT password_hash FROM users WHERE id = :id"), user
        ).scalar_one()
    user_id, session_id = verify_access_token(create_access_token(user["id"], credential))
    assert user_id == user["id"]
    assert session_id.version == 4


@pytest.mark.parametrize("failure", ["expired", "missing_expiry", "wrong_key", "bad_subject", "wrong_audience"])
def test_invalid_token_claims(failure):
    now = datetime.now(timezone.utc)
    payload = {
        "sub": "42",
        "iat": now,
        "exp": now + timedelta(minutes=1),
        "jti": str(uuid4()),
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
    }
    if failure == "wrong_audience":
        payload["aud"] = "different-api"
    key = JWT_SECRET_KEY
    if failure == "expired":
        payload["exp"] = now - timedelta(seconds=1)
    if failure == "missing_expiry":
        del payload["exp"]
    if failure == "wrong_key":
        key = "untrusted-key-for-testing" * 3
    if failure == "bad_subject":
        payload["sub"] = "missing-id"

    token = jwt.encode(payload, key, algorithm=JWT_ALGORITHM)
    with pytest.raises(jwt.InvalidTokenError):
        verify_access_token(token)


def test_registration_login_and_current_user(api_client, db, account):
    user, headers = account("viewer@example.com", role="admin")
    assert user.keys() == {"id", "email"}
    me = api_client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json() == {**user, "role": "viewer"}

    with db.connect() as connection:
        stored_hash = connection.execute(
            text("SELECT password_hash FROM users WHERE id = :id"), user
        ).scalar_one()
    assert stored_hash.startswith("$argon2id$")

    login = api_client.post("/auth/login", json={"email": user["email"], "password": "wrong"})
    missing = api_client.post("/auth/login", json={"email": "missing@example.com", "password": "wrong"})
    assert login.status_code == missing.status_code == 401
    assert login.json() == missing.json()
    duplicate = api_client.post(
        "/auth/register", json={"email": user["email"], "password": "some-longer-password"}
    )
    assert duplicate.status_code == 409


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/products/", None),
        ("GET", "/products/search?search=box", None),
        ("GET", "/products/1", None),
        ("GET", "/products/1/movements", None),
        ("POST", "/products/", {"name": "Box", "price": "1.25", "stock": 5}),
        ("PATCH", "/products/1", {"name": "New Box"}),
        ("DELETE", "/products/1", None),
        ("POST", "/products/1/movements", {"movement_type": "OUT", "quantity": 2}),
    ],
)
def test_product_routes_require_authentication(api_client, method, path, body):
    response = api_client.request(method, path, json=body)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_viewer_can_read_but_cannot_write(api_client, account):
    _, headers = account("reader@example.com")
    assert api_client.get("/products/", headers=headers).status_code == 200
    for method, path, payload in [
        ("POST", "/products/", {"name": "Box", "price": "1.25", "stock": 5}),
        ("PATCH", "/products/1", {"price": "2.50"}),
        ("DELETE", "/products/1", None),
        ("POST", "/products/1/movements", {"movement_type": "OUT", "quantity": 2}),
    ]:
        assert api_client.request(method, path, headers=headers, json=payload).status_code == 403


def test_live_account_role_and_token_rejection(api_client, db, account):
    user, headers = account("admin@example.com", admin=True)
    product = {"name": "Box", "price": "1.25", "stock": 0}
    assert api_client.post("/products/", headers=headers, json=product).status_code == 201

    with db.begin() as connection:
        connection.execute(text("UPDATE users SET role = 'viewer' WHERE id = :id"), user)
    assert api_client.post("/products/", headers=headers, json=product).status_code == 403

    with db.begin() as connection:
        connection.execute(text("DELETE FROM users WHERE id = :id"), user)
    assert api_client.get("/auth/me", headers=headers).status_code == 401
    invalid = api_client.get("/products/", headers={"Authorization": "Bearer invalid"})
    assert invalid.status_code == 401


def test_registration_is_closed_without_explicit_opt_in(api_client, monkeypatch):
    monkeypatch.setattr(auth, "ALLOW_PUBLIC_REGISTRATION", False)
    response = api_client.post(
        "/auth/register",
        json={"email": "new@example.com", "password": "long-enough-test-password"},
    )
    assert response.status_code == 403


def test_log_out_invalidates_only_that_session(api_client, account):
    user, first_headers = account("two-sessions@example.com")
    second = api_client.post(
        "/auth/login", json={"email": user["email"], "password": "inventory-test-password"}
    )
    assert second.status_code == 200
    assert second.headers["Cache-Control"] == "no-store"
    second_headers = {"Authorization": f"Bearer {second.json()['access_token']}"}
    logout = api_client.post("/auth/logout", headers=first_headers)
    assert logout.status_code == 204
    assert not logout.content
    assert api_client.get("/auth/me", headers=first_headers).status_code == 401
    assert api_client.get("/auth/me", headers=second_headers).status_code == 200


def test_login_limit_counts_failed_attempts_and_resets_after_expiry(api_client, account, db):
    user, _ = account("limited@example.com")
    wrong = {"email": user["email"], "password": "wrong"}
    for _ in range(auth.LOGIN_PER_ACCOUNT - 1):
        assert api_client.post("/auth/login", json=wrong).status_code == 401

    correct = {**wrong, "password": "inventory-test-password"}
    limited = api_client.post("/auth/login", json=correct)
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0

    with db.begin() as connection:
        connection.execute(text("UPDATE auth_rate_limits SET expires_at = CURRENT_TIMESTAMP"))
    assert api_client.post("/auth/login", json=correct).status_code == 200


def test_login_address_limit_spans_accounts(api_client, monkeypatch):
    monkeypatch.setattr(auth, "LOGIN_PER_ADDRESS", 2)
    for email in ["a@example.com", "b@example.com"]:
        assert api_client.post("/auth/login", json={"email": email, "password": "wrong"}).status_code == 401

    response = api_client.post("/auth/login", json={"email": "c@example.com", "password": "wrong"})
    assert response.status_code == 429


def test_public_signup_is_rate_limited(api_client, monkeypatch):
    monkeypatch.setattr(auth, "REGISTRATIONS_PER_ADDRESS", 1)
    password = "long-enough-test-password"
    first = api_client.post("/auth/register", json={"email": "a@example.com", "password": password})
    assert first.status_code == 201
    other = api_client.post("/auth/register", json={"email": "b@example.com", "password": password})
    assert other.status_code == 429


def test_validation_does_not_echo_submitted_password(api_client):
    password = "short-secret"
    response = api_client.post(
        "/auth/register", json={"email": "test@example.com", "password": password}
    )
    assert response.status_code == 422
    assert password not in response.text


def test_password_reset_revokes_sessions_and_replaces_credentials(api_client, db, account):
    user, old_headers = account("reset@example.com")
    with db.connect() as connection:
        old_hash = connection.execute(
            text("SELECT password_hash FROM users WHERE id = :id"), user
        ).scalar_one()

    new_password = "a-different-long-password"
    assert reset_account_password(db, UserCreate(email=user["email"], password=new_password))
    assert create_access_token(user["id"], old_hash) is None
    assert api_client.get("/auth/me", headers=old_headers).status_code == 401
    old = {"email": user["email"], "password": "inventory-test-password"}
    assert api_client.post("/auth/login", json=old).status_code == 401
    new = {**old, "password": new_password}
    assert api_client.post("/auth/login", json=new).status_code == 200
