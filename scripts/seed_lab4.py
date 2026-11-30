import os
from getpass import getpass
from pathlib import Path
from uuid import UUID

import psycopg
from argon2 import PasswordHasher

from domprozrachno.config import get_settings

DEMO_USERS = (
    (101, "resident@example.test", "resident", None),
    (102, "other@example.test", "resident", None),
    (103, "accountant@example.test", "accountant", 10),
    (104, "representative@example.test", "representative", 10),
    (105, "accountant-other@example.test", "accountant", 20),
)
INSERT_USER = """
    INSERT INTO users (id, email, password_hash, role, organization_id)
    VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
"""


def demo_id(number: int) -> UUID:
    return UUID(f"00000000-0000-4000-8000-{number:012d}")


def main() -> None:
    settings = get_settings()
    if settings.app_env == "production":
        raise SystemExit("Учебные данные разрешены только на локальном или тестовом стенде.")
    password = os.environ.get("LAB_DEMO_PASSWORD") or getpass("Пароль учебных пользователей: ")
    if len(password) < 12:
        raise SystemExit("Введите пароль длиной от 12 символов.")
    hasher = PasswordHasher()
    with psycopg.connect(str(settings.database_url)) as connection:
        connection.execute(Path("seeds/01_demo.sql").read_text(encoding="utf-8"))
        with connection.cursor() as cursor:
            cursor.executemany(
                INSERT_USER,
                [
                    (
                        demo_id(number),
                        email,
                        hasher.hash(password),
                        role,
                        demo_id(org) if org else None,
                    )
                    for number, email, role, org in DEMO_USERS
                ],
            )
    print("Синтетические записи загружены.")


if __name__ == "__main__":
    main()
