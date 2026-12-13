from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from database import engine

MIGRATIONS = Path(__file__).with_name("migrations")
MIGRATION_LOCK = 413079718


def run_migrations(database: Engine = engine) -> list[str]:
    with database.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK})
        connection.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        applied = set(connection.execute(text("SELECT name FROM schema_migrations")).scalars())
        pending = []
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            if migration.name in applied:
                continue
            connection.exec_driver_sql(
                migration.read_text(encoding="utf-8"),
                execution_options={"no_parameters": True},
            )
            connection.execute(
                text("INSERT INTO schema_migrations (name) VALUES (:name)"),
                {"name": migration.name},
            )
            pending.append(migration.name)
    return pending


if __name__ == "__main__":
    applied = run_migrations()
    print("Applied: " + ", ".join(applied) if applied else "Database schema is up to date")
