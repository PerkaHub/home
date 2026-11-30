import argparse
from pathlib import Path
from secrets import token_urlsafe


def main() -> None:
    parser = argparse.ArgumentParser(description="Подготовить настройки учебного стенда.")
    parser.add_argument(
        "--docker", action="store_true", help="Использовать имя базы в сети Compose."
    )
    args = parser.parse_args()
    dsn_host = "db:5432" if args.docker else "127.0.0.1:55432"
    dsn = f"postgresql://domprozrachno:local-only@{dsn_host}/domprozrachno"
    with Path(".env").open("x", encoding="utf-8") as output:
        output.write(f"DATABASE_URL={dsn}\nAPP_ENV=development\n")
        for name in ("JWT_SECRET", "PROVIDER_SECRET", "SCHEDULER_SECRET"):
            output.write(f"{name}={token_urlsafe(48)}\n")
    print("Создан локальный .env.")


if __name__ == "__main__":
    main()
