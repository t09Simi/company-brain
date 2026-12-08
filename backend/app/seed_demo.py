from argon2 import PasswordHasher

from app.db import connect_database

DEMO_EMAIL = "ravi@example.test"
DEMO_PASSWORD = "CompanyBrainDemo-2026"


def main() -> None:
    password_hash = PasswordHasher().hash(DEMO_PASSWORD)
    with connect_database() as connection:
        result = connection.execute(
            """
            INSERT INTO users (email, display_name, password_hash)
            VALUES (%s, %s, %s)
            ON CONFLICT (email) DO NOTHING
            """,
            (DEMO_EMAIL, "Ravi", password_hash),
        )
        created = result.rowcount == 1

    if created:
        print(f"Created local demo account {DEMO_EMAIL}.")
    else:
        print(f"Local demo account {DEMO_EMAIL} already exists.")


if __name__ == "__main__":
    main()
