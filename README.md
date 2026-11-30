# ДомПрозрачно

Учебная платформа для проверки начислений, расходов дома и результата тестовой оплаты. Команда проекта — Белянский Глеб, Опекин Егор и Рогачев Егор.

## Запуск

Понадобятся Python 3.12, uv и Docker Compose. Выполните команды из корня проекта.

```powershell
uv sync --locked
uv run --locked python scripts/init_lab4.py
docker compose up -d --build --wait
uv run --locked python scripts/seed_lab4.py
```

Скрипт инициализации создаёт `.env` с локальными секретами. Загрузчик попросит задать общий пароль синтетических записей длиной от 12 символов. Повторная загрузка сохраняет существующих пользователей и их пароли. Сервис доступен через [Swagger UI](http://127.0.0.1:8080/docs). [Живость](http://127.0.0.1:8080/health) и [версия](http://127.0.0.1:8080/version) проверяются отдельно.

## Демонстрация

1. Войдите через `POST /v1/sessions` как `representative@example.test`, используя заданный пароль. Передайте `access_token` через кнопку **Authorize**.
2. Создайте приглашение на лицевой счёт `00000000-0000-4000-8000-000000000001`. Войдите как `resident@example.test` и примите код на `POST /v1/memberships`.
3. Войдите как `accountant@example.test`. Создайте черновик для того же счёта и опубликуйте его на `POST /v1/charges/{charge_id}/publications`. В OpenAPI есть пример черновика.
4. Войдите как житель. Откройте начисление и запросите условия оплаты. Создайте попытку с уникальным `Idempotency-Key`.

Раздел вывода платёжного результата проверяется подписанными событиями учебного контура в интеграционных тестах. Для внешней тестовой оплаты нужны реквизиты и контракт выбранного провайдера.

## Проверки

```powershell
$env:LAB4_TEST_DSN = 'postgresql://domprozrachno:local-only@127.0.0.1:55432/postgres'
uv run --locked pytest --cov
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked python scripts/check_architecture.py boundaries --self-test
uv run --locked python scripts/check_docs.py
uv run --locked python scripts/explain_lab4.py
npx --yes @redocly/cli lint docs/api/openapi.yaml --extends minimal
```

Тесты PostgreSQL создают временные базы с префиксом `lab4_` и удаляют их после прогона. Для них нужна отдельная учебная роль с правом создания баз. Подставьте адрес учебного PostgreSQL, если использовали другой порт.

## Документы

- [Отчёт ЛР 4](docs/lab-m09-m10.md), [модель данных](docs/architecture/data-notes.md) и [контракт API](docs/api/README.md).
- [Архитектура](docs/architecture/overview.md), [ADR](docs/adr/README.md) и [матрица прослеживаемости](docs/traceability.md).
- [Требования](docs/requirements.md), [ЛР 3](docs/lab-m07-m08.md) и [журнал изменений](docs/CHANGELOG.md).
