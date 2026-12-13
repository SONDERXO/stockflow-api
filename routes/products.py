from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.engine import Connection, RowMapping

from database import engine
from schemas import (
    MAX_STOCK,
    MovementType,
    ProductCreate,
    ProductResponse,
    ProductUpdate,
    StockMovementCreate,
    StockMovementResponse,
)
from security import get_current_user, require_admin

router = APIRouter(
    prefix="/products",
    tags=["Products"],
    dependencies=[Depends(get_current_user)],
)


def product_data(row: RowMapping) -> dict:
    product = dict(row)
    product["price"] = format(row["price"], "f")
    return product


def product_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Product not found")


def record_movement(
    connection: Connection, product_id: int, movement_type: MovementType, quantity: int
) -> dict:
    movement = connection.execute(
        text("""
            INSERT INTO stock_movements (product_id, movement_type, quantity)
            VALUES (:product_id, :movement_type, :quantity)
            RETURNING id, product_id, movement_type, quantity, created_at
        """),
        {"product_id": product_id, "movement_type": movement_type, "quantity": quantity},
    ).mappings().one()
    return dict(movement)


@router.get("/search", response_model=list[ProductResponse])
def search_products(
    search: str = Query(max_length=200),
    page: int = Query(default=1, ge=1, le=2_147_483_647),
    limit: int = Query(default=10, ge=1, le=100),
):
    with engine.connect() as connection:
        products = connection.execute(
            text("""
                SELECT id, name, price, stock, is_active FROM products
                WHERE is_active = TRUE AND name ILIKE :search
                ORDER BY id
                LIMIT :limit OFFSET :offset
            """),
            {"search": f"%{search}%", "limit": limit, "offset": (page - 1) * limit},
        ).mappings().all()
    return [product_data(product) for product in products]


@router.get("/{product_id}", response_model=ProductResponse)
def get_product(product_id: int):
    with engine.connect() as connection:
        product = connection.execute(
            text("""
                SELECT id, name, price, stock, is_active FROM products
                WHERE id = :id AND is_active = TRUE
            """),
            {"id": product_id},
        ).mappings().one_or_none()
    if product is None:
        raise product_not_found()
    return product_data(product)


@router.post("/", status_code=201, response_model=ProductResponse, dependencies=[Depends(require_admin)])
def create_products(product: ProductCreate):
    with engine.begin() as connection:
        created = connection.execute(
            text("""
                INSERT INTO products (name, price, stock)
                VALUES (:name, :price, :stock)
                RETURNING id, name, price, stock, is_active
            """),
            product.model_dump(),
        ).mappings().one()
        if product.stock:
            record_movement(connection, created["id"], "IN", product.stock)
    return product_data(created)


@router.patch("/{product_id}", response_model=ProductResponse, dependencies=[Depends(require_admin)])
def update_product(product_id: int, updates: ProductUpdate):
    if updates.name is None and updates.price is None:
        return get_product(product_id)

    with engine.begin() as connection:
        updated = connection.execute(
            text("""
                UPDATE products
                SET name = COALESCE(:name, name), price = COALESCE(:price, price)
                WHERE id = :id AND is_active = TRUE
                RETURNING id, name, price, stock, is_active
            """),
            {"id": product_id, **updates.model_dump()},
        ).mappings().one_or_none()
    if updated is None:
        raise product_not_found()
    return product_data(updated)


@router.delete("/{product_id}", response_model=ProductResponse, dependencies=[Depends(require_admin)])
def delete_product(product_id: int):
    with engine.begin() as connection:
        deleted = connection.execute(
            text("""
                UPDATE products
                SET is_active = FALSE
                WHERE id = :id AND is_active = TRUE
                RETURNING id, name, price, stock, is_active
            """),
            {"id": product_id},
        ).mappings().one_or_none()
    if deleted is None:
        raise product_not_found()
    return product_data(deleted)


@router.post(
    "/{product_id}/movements",
    status_code=201,
    response_model=StockMovementResponse,
    dependencies=[Depends(require_admin)],
)
def create_stock_movement(product_id: int, movement: StockMovementCreate):
    change = movement.quantity if movement.movement_type == "IN" else -movement.quantity

    with engine.begin() as connection:
        updated_id = connection.execute(
            text("""
                UPDATE products
                SET stock = CAST(stock AS BIGINT) + :change
                WHERE id = :id AND is_active = TRUE
                    AND CAST(stock AS BIGINT) + :change BETWEEN 0 AND :max_stock
                RETURNING id
            """),
            {"id": product_id, "change": change, "max_stock": MAX_STOCK},
        ).scalar_one_or_none()

        if updated_id is None:
            exists = connection.execute(
                text("SELECT id FROM products WHERE id = :id AND is_active = TRUE"),
                {"id": product_id},
            ).scalar_one_or_none()
            if exists is None:
                raise product_not_found()
            detail = "Stock limit exceeded" if change > 0 else "Insufficient stock"
            raise HTTPException(status_code=400, detail=detail)

        return record_movement(connection, product_id, movement.movement_type, movement.quantity)


@router.get("/{product_id}/movements", response_model=list[StockMovementResponse])
def get_stock_movements(
    product_id: int,
    movement_type: MovementType | None = None,
    page: int = Query(default=1, ge=1, le=2_147_483_647),
    limit: int = Query(default=10, ge=1, le=100),
):
    # A left join distinguishes a missing product from an existing product with no matching rows.
    movement_filter = "AND movement_type = :movement_type" if movement_type is not None else ""
    query = text(f"""
        SELECT history.id, history.product_id, history.movement_type, history.quantity, history.created_at
        FROM products
        LEFT JOIN LATERAL (
            SELECT id, product_id, movement_type, quantity, created_at FROM stock_movements
            WHERE product_id = products.id
            {movement_filter}
            ORDER BY created_at DESC, id DESC
            LIMIT :limit OFFSET :offset
        ) AS history ON TRUE
        WHERE products.id = :product_id AND products.is_active = TRUE
        ORDER BY history.created_at DESC, history.id DESC
    """)
    params = {"product_id": product_id, "limit": limit, "offset": (page - 1) * limit}
    if movement_type is not None:
        params["movement_type"] = movement_type

    with engine.connect() as connection:
        rows = connection.execute(query, params).mappings().all()
    if not rows:
        raise product_not_found()
    return [dict(row) for row in rows if row["id"] is not None]


@router.get("/", response_model=list[ProductResponse])
def get_all_products(
    page: int = Query(default=1, ge=1, le=2_147_483_647),
    limit: int = Query(default=10, ge=1, le=100),
    search: str | None = Query(default=None, max_length=200),
    min_price: Decimal | None = Query(default=None, ge=0),
    max_price: Decimal | None = Query(default=None, ge=0),
    low_stock: int | None = Query(default=None, ge=0),
    sort_by: Literal["id", "name", "price", "stock"] = "id",
    sort_order: Literal["asc", "desc"] = "asc",
):
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(status_code=400, detail="Minimum price cannot exceed maximum price")

    filters = ["is_active = TRUE"]
    params = {"limit": limit, "offset": (page - 1) * limit}
    if search:
        filters.append("name ILIKE :search")
        params["search"] = f"%{search}%"
    if min_price is not None:
        filters.append("price >= :min_price")
        params["min_price"] = min_price
    if max_price is not None:
        filters.append("price <= :max_price")
        params["max_price"] = max_price
    if low_stock is not None:
        filters.append("stock <= :low_stock")
        params["low_stock"] = low_stock

    where_clause = " AND ".join(filters)
    ordering = f"{sort_by} {sort_order}"
    if sort_by != "id":
        ordering += ", id ASC"
    query = text(f"""
        SELECT id, name, price, stock, is_active FROM products
        WHERE {where_clause}
        ORDER BY {ordering}
        LIMIT :limit OFFSET :offset
    """)
    with engine.connect() as connection:
        products = connection.execute(query, params).mappings().all()
    return [product_data(product) for product in products]
