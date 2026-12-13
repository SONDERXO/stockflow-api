from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from main import app


def test_openapi_documents_inventory_responses():
    spec = app.openapi()
    movement_path = "/products/{product_id}/movements"
    operations = [
        ("/products/", "get", "200", "ProductResponse", True),
        ("/products/", "post", "201", "ProductResponse", False),
        ("/products/search", "get", "200", "ProductResponse", True),
        ("/products/{product_id}", "get", "200", "ProductResponse", False),
        ("/products/{product_id}", "patch", "200", "ProductResponse", False),
        ("/products/{product_id}", "delete", "200", "ProductResponse", False),
        (movement_path, "get", "200", "StockMovementResponse", True),
        (movement_path, "post", "201", "StockMovementResponse", False),
    ]
    for path, method, status, model, is_list in operations:
        response = spec["paths"][path][method]["responses"][status]
        schema = response["content"]["application/json"]["schema"]
        if is_list:
            assert schema.get("type") == "array"
            schema = schema["items"]
        assert schema["$ref"] == f"#/components/schemas/{model}"

    schemas = spec["components"]["schemas"]
    product = schemas["ProductResponse"]["properties"]
    assert set(product) == {"id", "name", "price", "stock", "is_active"}
    assert product["price"]["type"] == "string"
    movement = schemas["StockMovementResponse"]["properties"]
    assert set(movement) == {"id", "product_id", "movement_type", "quantity", "created_at"}
    assert movement["created_at"]["format"] == "date-time"


def create_product(client, headers, name="Box", price="12.30", stock=10):
    response = client.post(
        "/products/", headers=headers, json={"name": name, "price": price, "stock": stock}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_product_lifecycle_and_exact_prices(api_client, admin_headers):
    expensive = create_product(api_client, admin_headers, "Desk", "9999999999999999.99", 3)
    cheap = create_product(api_client, admin_headers, "Desk lamp", "0.10", 0)
    assert expensive["price"] == "9999999999999999.99"
    assert cheap["price"] == "0.10"

    response = api_client.get("/products/search?search=deSK", headers=admin_headers)
    assert [row["id"] for row in response.json()] == [expensive["id"], cheap["id"]]
    search_page = api_client.get(
        "/products/search?search=desk&page=2&limit=1", headers=admin_headers
    )
    assert [row["id"] for row in search_page.json()] == [cheap["id"]]
    params = {"min_price": "0.10", "max_price": "12.50", "low_stock": 1}
    response = api_client.get("/products/", params=params, headers=admin_headers)
    assert [row["id"] for row in response.json()] == [cheap["id"]]
    response = api_client.get(
        "/products/", params={"sort_by": "price", "page": 2, "limit": 1}, headers=admin_headers
    )
    assert [row["id"] for row in response.json()] == [expensive["id"]]
    invalid = api_client.get("/products/?min_price=9&max_price=8", headers=admin_headers)
    assert invalid.status_code == 400

    path = f"/products/{expensive['id']}"
    patched = api_client.patch(path, headers=admin_headers, json={"price": "10.29"})
    assert patched.json()["price"] == "10.29"
    assert patched.json()["stock"] == 3
    assert api_client.patch(path, headers=admin_headers, json={"stock": 99}).status_code == 422
    assert api_client.delete(path, headers=admin_headers).json()["is_active"] is False
    assert api_client.get(path, headers=admin_headers).status_code == 404
    assert api_client.get(f"{path}/movements", headers=admin_headers).status_code == 404


def test_stock_movement_history_and_validation(api_client, admin_headers):
    product = create_product(api_client, admin_headers, stock=7)
    path = f"/products/{product['id']}/movements"
    opening = api_client.get(path, headers=admin_headers).json()
    assert [(row["movement_type"], row["quantity"]) for row in opening] == [("IN", 7)]

    payload = {"movement_type": "OUT", "quantity": 5}
    recorded = api_client.post(path, headers=admin_headers, json=payload)
    assert recorded.status_code == 201
    missing = api_client.post(path, headers=admin_headers, json=payload)
    assert missing.status_code == 400
    assert missing.json()["detail"] == "Insufficient stock"

    too_large = api_client.post(
        path, headers=admin_headers, json={"movement_type": "IN", "quantity": 2_147_483_647}
    )
    assert too_large.status_code == 400
    assert too_large.json()["detail"] == "Stock limit exceeded"
    filtered = api_client.get(f"{path}?movement_type=OUT", headers=admin_headers)
    assert filtered.json() == [recorded.json()]
    second = api_client.get(f"{path}?page=2&limit=1", headers=admin_headers)
    assert second.json() == opening
    empty = api_client.get(f"{path}?page=3&limit=1", headers=admin_headers)
    assert empty.status_code == 200
    assert empty.json() == []
    assert api_client.get(f"/products/{product['id']}", headers=admin_headers).json()["stock"] == 2


def test_simultaneous_withdrawals_cannot_oversell(api_client, admin_headers):
    product = create_product(api_client, admin_headers)
    path = f"/products/{product['id']}/movements"
    start = Barrier(2)

    def withdraw():
        start.wait(timeout=10)
        return api_client.post(
            path, headers=admin_headers, json={"movement_type": "OUT", "quantity": 7}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(withdraw) for _ in range(2)]
        assert sorted(request.result(timeout=15).status_code for request in requests) == [201, 400]

    current = api_client.get(f"/products/{product['id']}", headers=admin_headers)
    assert current.json()["stock"] == 3
    moves = api_client.get(f"{path}?movement_type=OUT", headers=admin_headers)
    assert [movement["quantity"] for movement in moves.json()] == [7]


def test_metadata_update_preserves_interleaved_stock_change(api_client, db, admin_headers):
    product = create_product(api_client, admin_headers)
    path = f"/products/{product['id']}"
    patch_ready = Event()
    resume_patch = Event()

    def pause_patch(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("UPDATE products") and "SET name" in statement:
            patch_ready.set()
            assert resume_patch.wait(timeout=10)

    event.listen(db, "before_cursor_execute", pause_patch)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            patch = pool.submit(api_client.patch, path, headers=admin_headers, json={"name": "Crate"})
            try:
                assert patch_ready.wait(timeout=10)
                result = api_client.post(
                    f"{path}/movements",
                    headers=admin_headers,
                    json={"movement_type": "IN", "quantity": 4},
                )
                assert result.status_code == 201
            finally:
                resume_patch.set()
            response = patch.result(timeout=15)
            assert response.status_code == 200
    finally:
        event.remove(db, "before_cursor_execute", pause_patch)

    current = api_client.get(path, headers=admin_headers).json()
    assert current["name"] == "Crate"
    assert current["stock"] == 14


def test_stock_mutations_roll_back_if_history_insert_fails(api_client, db, admin_headers):
    product = create_product(api_client, admin_headers, stock=0)
    with db.begin() as connection:
        connection.execute(text(
            "ALTER TABLE stock_movements ADD CONSTRAINT block_movements CHECK (FALSE)"
        ))

    with pytest.raises(IntegrityError):
        api_client.post(
            f"/products/{product['id']}/movements",
            headers=admin_headers,
            json={"movement_type": "IN", "quantity": 1},
        )
    with pytest.raises(IntegrityError):
        create_product(api_client, admin_headers, name="Rolled back", stock=1)

    listed = api_client.get("/products/", headers=admin_headers).json()
    assert [(row["name"], row["stock"]) for row in listed] == [("Box", 0)]
