ALTER TABLE users
    ADD COLUMN role TEXT NOT NULL DEFAULT 'viewer',
    ALTER COLUMN email SET NOT NULL,
    ALTER COLUMN password_hash SET NOT NULL,
    ADD CONSTRAINT stockflow_user_role CHECK (role IN ('viewer', 'admin'));

CREATE UNIQUE INDEX IF NOT EXISTS users_email_key ON users (email);

ALTER TABLE products
    ALTER COLUMN name SET NOT NULL,
    ALTER COLUMN price TYPE NUMERIC USING price::NUMERIC,
    ALTER COLUMN price SET NOT NULL,
    ALTER COLUMN stock SET NOT NULL,
    ALTER COLUMN is_active SET NOT NULL,
    ALTER COLUMN is_active SET DEFAULT TRUE,
    ADD CONSTRAINT stockflow_product_price CHECK (price > 0 AND price < 'Infinity'::NUMERIC),
    ADD CONSTRAINT stockflow_product_stock CHECK (stock BETWEEN 0 AND 2147483647);

ALTER TABLE stock_movements
    ALTER COLUMN product_id SET NOT NULL,
    ALTER COLUMN movement_type SET NOT NULL,
    ALTER COLUMN quantity SET NOT NULL,
    ALTER COLUMN created_at SET NOT NULL,
    ALTER COLUMN created_at SET DEFAULT CURRENT_TIMESTAMP,
    ADD CONSTRAINT stockflow_movement_type CHECK (movement_type IN ('IN', 'OUT')),
    ADD CONSTRAINT stockflow_movement_quantity CHECK (quantity BETWEEN 1 AND 2147483647);

CREATE INDEX stockflow_movement_history_idx
    ON stock_movements (product_id, created_at DESC, id DESC);
