from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import text

from accounts import create_account, password_hash
from auth_limits import (
    LOGIN_PER_ACCOUNT,
    LOGIN_PER_ADDRESS,
    REGISTRATIONS_PER_ADDRESS,
    client_address,
    limit_auth_attempt,
)
from config import ALLOW_PUBLIC_REGISTRATION
from database import engine
from schemas import CurrentUser, TokenResponse, UserCreate, UserLogin, UserResponse
from security import AuthenticatedSession, create_access_token, get_current_session, get_current_user

router = APIRouter(prefix="/auth", tags=["Authentication"])
dummy_password_hash = password_hash.hash("StockFlow password verification placeholder")


@router.post("/register", status_code=201, response_model=UserResponse)
def register_user(user: UserCreate, request: Request):
    if not ALLOW_PUBLIC_REGISTRATION:
        raise HTTPException(status_code=403, detail="Public registration is disabled")

    limit_auth_attempt(engine, ("register-ip", client_address(request), REGISTRATIONS_PER_ADDRESS))
    new_user = create_account(engine, user)
    if new_user is None:
        raise HTTPException(status_code=409, detail="This account already exists")
    return dict(new_user)


@router.post("/login", response_model=TokenResponse)
def login_user(user: UserLogin, request: Request, response: Response):
    limit_auth_attempt(
        engine,
        ("login-ip", client_address(request), LOGIN_PER_ADDRESS),
        ("login-account", user.email.casefold(), LOGIN_PER_ACCOUNT),
    )
    with engine.connect() as connection:
        account = connection.execute(
            text("SELECT id, password_hash FROM users WHERE email = :email"),
            {"email": user.email},
        ).mappings().one_or_none()

    stored_hash = account["password_hash"] if account is not None else dummy_password_hash
    password_matches = password_hash.verify(user.password, stored_hash)
    if account is None or not password_matches:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(account["id"], stored_hash)
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(access_token=token, token_type="bearer")


@router.post("/logout", status_code=204)
def logout(session: Annotated[AuthenticatedSession, Depends(get_current_session)]):
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM auth_sessions WHERE id = :id"), {"id": session.id})


@router.get("/me", response_model=CurrentUser)
def read_current_user(user: Annotated[CurrentUser, Depends(get_current_user)]):
    return user
