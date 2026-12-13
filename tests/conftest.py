import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg://unused@127.0.0.1/unused"
)
os.environ["JWT_SECRET_KEY"] = "stockflow-tests-only-" * 3
os.environ["JWT_ALGORITHM"] = "HS256"
os.environ["ALLOW_PUBLIC_REGISTRATION"] = "false"
os.environ["JWT_ACCESS_TOKEN_EXPIRE_MINUTES"] = "30"

import security
from main import app
from migrate import run_migrations
from routes import auth, products

PASSWORD = "inventory-test-password"


@pytest.fixture
def empty_db():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to a disposable PostgreSQL database")

    schema = f"stockflow_test_{uuid4().hex}"
    owner = create_engine(url)
    with owner.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))

    database = create_engine(url, connect_args={"options": f"-c search_path={schema}"})
    try:
        yield database
    finally:
        database.dispose()
        with owner.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        owner.dispose()


@pytest.fixture
def db(empty_db):
    run_migrations(empty_db)
    return empty_db


@pytest.fixture
def api_client(db, monkeypatch):
    for module in (auth, products, security):
        monkeypatch.setattr(module, "engine", db)
    monkeypatch.setattr(auth, "ALLOW_PUBLIC_REGISTRATION", True)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def account(api_client, db):
    def create(email, *, admin=False, **registration_fields):
        credentials = {"email": email, "password": PASSWORD}
        response = api_client.post("/auth/register", json={**credentials, **registration_fields})
        assert response.status_code == 201, response.text
        user_data = response.json()
        if admin:
            with db.begin() as connection:
                connection.execute(
                    text("UPDATE users SET role = 'admin' WHERE id = :id"), user_data
                )
        login = api_client.post("/auth/login", json=credentials)
        assert login.status_code == 200, login.text
        token = login.json()
        assert token["token_type"] == "bearer"
        return user_data, {"Authorization": f"Bearer {token['access_token']}"}

    return create


@pytest.fixture
def admin_headers(account):
    return account("admin@example.com", admin=True)[1]
