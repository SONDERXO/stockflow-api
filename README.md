# StockFlow API

StockFlow tracks products and stock movements in a shared inventory. It uses FastAPI, SQLAlchemy Core, and PostgreSQL. Swagger UI is at [localhost:8000/docs](http://localhost:8000/docs) once the API is running.

## Local setup

Use Python 3.13 and PostgreSQL 18. Create a PostgreSQL database and set its connection URL in `.env`. Copy `.env.example` if you are setting up a new checkout.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set `JWT_SECRET_KEY` in `.env` to the generated value and keep it private. The default token lifetime is 30 minutes.

```powershell
python -m migrate
python -m accounts create admin@example.com --role admin
python -m uvicorn main:app --reload
```

### Docker Compose

Set `JWT_SECRET_KEY` in `.env`, then run `docker compose up --build`. Compose starts PostgreSQL, applies the SQL migrations, and serves the API on `127.0.0.1:8000`. Create the first account with `docker compose exec api python -m accounts create admin@example.com --role admin`. The database uses a named volume and is reachable by the API container on the Compose network.

## Permissions

Use `python -m accounts create EMAIL` to provision a viewer and add `--role admin` to provision an administrator. Passwords are entered at an interactive prompt. Sign in by sending the email and password as JSON to `POST /auth/login`. Copy the returned `access_token` into Swagger UI's **Authorize** dialog, or send it as `Authorization: Bearer <access_token>`.

Viewers can read the shared inventory. Admins can also create, update, and deactivate products and record stock movements. `GET /auth/me` returns the current account and role. `POST /auth/logout` revokes the current session. Operators can revoke every session with `python -m accounts revoke EMAIL` or replace a compromised password with `python -m accounts reset-password EMAIL`, which also revokes every session.

Public registration is disabled by default. Set `ALLOW_PUBLIC_REGISTRATION=true` only for a local demo where anyone with a viewer account may read the shared inventory. The production Compose configuration keeps registration disabled.

Login accepts up to five attempts per account and 30 per source address within a five-minute window. When enabled, signup accepts five attempts per address within the same interval. The API returns HTTP 429 with a `Retry-After` header when a limit is reached.

## Endpoints

| Method | Path | Access |
| --- | --- | --- |
| GET | `/`, `/about` | Public |
| POST | `/auth/login` | Public |
| POST | `/auth/register` | Disabled by default |
| POST | `/auth/logout` | Signed in |
| GET | `/auth/me` | Signed in |
| GET | `/products/`, `/products/search`, `/products/{id}` | Signed in |
| GET | `/products/{id}/movements` | Signed in |
| POST | `/products/`, `/products/{id}/movements` | Admin |
| PATCH, DELETE | `/products/{id}` | Admin |

- Send product prices as decimal strings such as `"12.30"`. Responses return decimal strings to preserve precision.
- Creating a product with positive stock records an opening `IN` movement. Use the movement endpoint with `{"movement_type":"OUT","quantity":2}` to reduce stock. An insufficient deduction returns HTTP 400 and leaves stock and history intact.
- Product updates accept `name` and `price`. Deleting a product soft-deactivates it and hides it from product and movement reads.
- `GET /products/` supports `search`, `min_price`, `max_price`, `low_stock`, `sort_by`, `sort_order`, `page`, and `limit`. The dedicated search endpoint also supports `page` and `limit`. The movement endpoint supports `movement_type`, `page`, and `limit`.

## Database upgrades

Back up an existing StockFlow database before running `python -m migrate`. The migration adopts compatible `users`, `products`, and `stock_movements` tables and preserves existing rows. The role migration gives accounts from the original schema the viewer role. Upgrading to revocable sessions requires existing clients to sign in again. Existing movement history is preserved as recorded. The migration runs in a transaction and fails if existing rows violate the new constraints. Review existing viewer accounts before exposing the deployment.

## Production deployment

Use `deploy/compose.production.yaml` on a Docker host with a DNS hostname pointing to it, ports 80 and 443 available, and a reachable PostgreSQL database. Caddy terminates TLS. Only Caddy publishes ports to the host, and Uvicorn trusts forwarding headers only from Caddy's configured address. If the proxy subnet conflicts with the host network, set `STOCKFLOW_SUBNET`, `STOCKFLOW_CONTAINER_IP_RANGE`, and `STOCKFLOW_PROXY_IP` together. Use a proxy address inside the subnet and outside the automatic container address range.

1. Copy `deploy/.env.production.example` to `.env.production`. Fill in the hostname, a fresh JWT secret, and separate PostgreSQL URLs for the migration owner and runtime accounts. Keep this file private. For remote PostgreSQL, configure TLS with `sslmode=verify-full` and the server's trusted CA.
2. Create a runtime login named `stockflow_api` without database ownership, superuser, role creation, or database creation privileges. Use a separate owner for migrations, with ownership of the application's schema and existing objects.
3. Apply migrations with the owner. Then run `deploy/runtime-grants.sql` as the owner against the StockFlow database. The grant script assumes the default `public` schema and standard PostgreSQL sequence names. Adjust those references if your existing database uses custom names.
4. Provision the first admin and start the stack.

```sh
docker compose --env-file .env.production -f deploy/compose.production.yaml run --rm --build operator -m migrate
# Apply deploy/runtime-grants.sql with psql or your database provider's SQL console.
docker compose --env-file .env.production -f deploy/compose.production.yaml run --rm operator -m accounts create admin@example.com --role admin
docker compose --env-file .env.production -f deploy/compose.production.yaml up --build -d
```

Schedule `docker compose --env-file .env.production -f deploy/compose.production.yaml exec -T api python -m accounts prune` daily to remove expired sessions and counters. Confirm HTTPS works at the deployment hostname, public signup returns 403, and stock operations work through the proxy before putting real data into service.

## Repository layout

| Path | Purpose |
| --- | --- |
| `routes/` | Authentication and inventory endpoints |
| `migrations/` | Versioned PostgreSQL schema changes |
| `deploy/` | Production Compose, Caddy, and database grants |
| `scripts/` | Local diagnostics |
| `tests/` | PostgreSQL tests and the Docker HTTPS smoke test |

Run `python -m scripts.check_db` from the checkout root to check the configured database connection.

## Tests

Use a disposable PostgreSQL database for the integration tests. The suite creates and removes a fresh schema for each integration test.

```powershell
python -m pip install -r requirements-dev.txt
$env:TEST_DATABASE_URL = "postgresql+psycopg://stockflow:stockflow@127.0.0.1:5432/stockflow_test"
python -m pytest -q
```

GitHub Actions runs the PostgreSQL suite, audits Python dependencies, and checks the production Compose and Caddy configuration on pushes to main and on pull requests.
