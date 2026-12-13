from sqlalchemy import text

from database import engine


def main():
    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
    print("Database connection successful")


if __name__ == "__main__":
    main()
