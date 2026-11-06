from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from pwdlib import PasswordHash

from database import engine
from schemas import UserCreate, UserResponse, UserLogin

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)

password_hash = PasswordHash.recommended()

@router.post("/register", status_code=201, response_model=UserResponse)
def register_user(user: UserCreate):
    query = text("""
        SELECT id
        FROM users
        WHERE email = :email
    """)

    hashed_password = password_hash.hash(user.password)

    try:
        with engine.begin() as connection:
            result = connection.execute(
                query,
                {"email": user.email}
            )

            existing_user = result.mappings().first()

            if existing_user is not None:
                raise HTTPException(
                    status_code=409,
                    detail="This account already exists"
                )

            create_query = text("""
                INSERT INTO users (email, password_hash)
                VALUES (:email, :password_hash)
                RETURNING id, email
            """)
                
            result = connection.execute(
                create_query,
                {
                    "email": user.email,
                    "password_hash": hashed_password
                }
           )

            new_user = result.mappings().first()

    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise HTTPException(
                status_code=409,
                detail="This account already exists"
            ) from None
        raise

    return dict(new_user)

@router.post("/login")
def login_user(user: UserLogin):
    get_user = text("""
                    SELECT id, email, password_hash
                    FROM users
                    WHERE email = :email
                """)

    with engine.connect() as connection:
        result = connection.execute(
            get_user, 
            {"email": user.email}
        )

        retrieved_user = result.mappings().first()

    if retrieved_user is None or not password_hash.verify(
        user.password, # Plain password
        retrieved_user["password_hash"]): # Stored hash
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password"
        )

    return {
        "message": "Login successful"
    }