from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import text

from migrate import run_migrations


def test_fresh_migrations_are_safe_to_run_concurrently(empty_db):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run_migrations, [empty_db, empty_db]))
    assert sorted(len(result) for result in results) == [0, 3]
    assert run_migrations(empty_db) == []


def test_migration_preserves_legacy_data(empty_db):
    with empty_db.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE users (
                id SERIAL PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
            );
            CREATE TABLE products (
                id SERIAL PRIMARY KEY, name TEXT NOT NULL, price NUMERIC(10, 2) NOT NULL,
                stock INTEGER NOT NULL, is_active BOOLEAN NOT NULL DEFAULT TRUE
            );
            CREATE TABLE stock_movements (
                id SERIAL PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
                movement_type TEXT NOT NULL, quantity INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users (email, password_hash) VALUES ('legacy@example.com', 'old-hash');
            INSERT INTO products (name, price, stock, is_active) VALUES ('Old box', 19.95, 4, FALSE);
            INSERT INTO stock_movements (product_id, movement_type, quantity)
                VALUES (1, 'OUT', 3);
        """, execution_options={"no_parameters": True})

    assert len(run_migrations(empty_db)) == 3
    assert run_migrations(empty_db) == []
    with empty_db.connect() as connection:
        user = connection.execute(text("SELECT role, password_hash FROM users")).one()
        product = connection.execute(text("SELECT price, stock, is_active FROM products")).one()
        movements = connection.execute(text("SELECT movement_type, quantity FROM stock_movements")).all()
    assert tuple(user) == ("viewer", "old-hash")
    assert tuple(product) == (Decimal("19.95"), 4, False)
    assert [tuple(row) for row in movements] == [("OUT", 3)]
