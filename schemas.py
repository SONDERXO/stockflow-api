from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

MAX_STOCK = 2_147_483_647
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Price = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2)]
MovementType = Literal["IN", "OUT"]


class ProductCreate(BaseModel):
    name: NonEmptyText
    price: Price
    stock: int = Field(ge=0, le=MAX_STOCK)


class ProductUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: NonEmptyText | None = None
    price: Price | None = None


class StockMovementCreate(BaseModel):
    movement_type: MovementType
    quantity: int = Field(gt=0, le=MAX_STOCK)


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=15, max_length=128)


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class UserResponse(BaseModel):
    id: int
    email: EmailStr


class CurrentUser(UserResponse):
    role: Literal["viewer", "admin"]


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"]
