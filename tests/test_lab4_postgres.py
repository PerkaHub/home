import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hmac import digest
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from psycopg import sql
from pydantic import PostgresDsn, SecretStr

from domprozrachno.app import create_app
from domprozrachno.config import Settings

ACCOUNT = "00000000-0000-4000-8000-000000000001"
HOUSE = "00000000-0000-4000-8000-000000000011"
OTHER = "00000000-0000-4000-8000-000000000002"
PASSWORD = token_urlsafe(24)
PROVIDER_SECRET = token_urlsafe(48)
DEFAULT_DRAFT = {
    "period": "2026-11",
    "amount_minor": 30000,
    "lines": [{"service": "Вода", "basis": "Счётчик", "amount_minor": 30000}],
}


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    server = os.getenv("LAB4_TEST_DSN")
    if not server:
        pytest.skip("Укажите LAB4_TEST_DSN для проверок PostgreSQL.")
    name = f"lab4_{uuid4().hex}"
    with psycopg.connect(server, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        host = PostgresDsn(server).hosts()[0]
        url = str(PostgresDsn.build(scheme="postgresql", hosts=[host], path=name))
        monkeypatch.setenv("DATABASE_URL", url)
        try:
            yield url
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def seed(db: str) -> None:
    with psycopg.connect(db) as connection:
        connection.execute(Path("seeds/01_demo.sql").read_text(encoding="utf-8"))
        entries = [
            ("resident", "resident", None),
            ("other", "resident", None),
            ("accountant", "accountant", "00000000-0000-4000-8000-000000000010"),
            ("representative", "representative", "00000000-0000-4000-8000-000000000010"),
        ]
        encoded = PasswordHasher().hash(PASSWORD)
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO users (id,email,password_hash,role,organization_id) "
                "VALUES (%s,%s,%s,%s,%s)",
                [
                    (uuid4(), f"{email}@example.test", encoded, role, org)
                    for email, role, org in entries
                ],
            )


def app_settings(database: str) -> Settings:
    return Settings(
        database_url=PostgresDsn(database),
        app_env="test",
        jwt_secret=SecretStr(token_urlsafe(48)),
        provider_secret=SecretStr(PROVIDER_SECRET),
        scheduler_secret=SecretStr(token_urlsafe(48)),
        _env_file=None,
    )


def login(client: TestClient, role: str) -> tuple[dict[str, str], str]:
    response = client.post(
        "/v1/sessions", json={"email": f"{role}@example.test", "password": PASSWORD}
    )
    assert response.status_code == 201, response.text
    tokens = response.json()
    return {"Authorization": f"Bearer {tokens['access_token']}"}, tokens["refresh_token"]


def test_migrations_three_cycles_and_data_transfer(database: str) -> None:
    configuration = Config("alembic.ini")
    for _ in range(3):
        command.upgrade(configuration, "head")
        command.downgrade(configuration, "base")
    command.upgrade(configuration, "0003")
    with psycopg.connect(database) as db:
        db.execute(Path("seeds/01_demo.sql").read_text(encoding="utf-8"))
        charge_id = uuid4()
        db.execute(
            "INSERT INTO charges VALUES (%s, %s, '2026-11-01', 1, now(), NULL)",
            (charge_id, ACCOUNT),
        )
        db.execute(
            "INSERT INTO charge_lines VALUES (%s, %s, 0, 'Вода', 'Счётчик', 1)",
            (uuid4(), charge_id),
        )
    command.upgrade(configuration, "head")
    with psycopg.connect(database) as db:
        assert db.execute("SELECT calculation_basis FROM charge_lines").fetchone() == ("Счётчик",)
    command.downgrade(configuration, "0003")
    with psycopg.connect(database) as db:
        assert db.execute("SELECT basis FROM charge_lines").fetchone() == ("Счётчик",)


def test_audit_failure_rolls_back_publication(database: str) -> None:
    command.upgrade(Config("alembic.ini"), "head")
    seed(database)
    with TestClient(create_app(app_settings(database))) as client:
        accountant, _ = login(client, "accountant")
        draft = client.post(
            f"/v1/accounts/{ACCOUNT}/charges", headers=accountant, json=DEFAULT_DRAFT
        )
        path = draft.headers["Location"] + "/publications"
        with psycopg.connect(database) as db:
            db.execute("ALTER TABLE audit_log ADD CONSTRAINT reject_entry CHECK (false)")
        assert client.post(path, headers=accountant).status_code == 500
        with psycopg.connect(database) as db:
            assert db.execute("SELECT published_at FROM charges").fetchone() == (None,)
            assert db.execute("SELECT count(*) FROM event_outbox").fetchone() == (0,)
            db.execute("ALTER TABLE audit_log DROP CONSTRAINT reject_entry")
        headers = {**accountant, "X-Request-Id": "audit-confirm"}
        assert client.post(path, headers=headers).status_code == 201
        with psycopg.connect(database) as db:
            assert db.execute(
                "SELECT action, subject_id::text, actor_id IS NOT NULL, request_id FROM audit_log"
            ).fetchall() == [("charge.published", draft.json()["id"], True, "audit-confirm")]


def test_role_boundaries_publication_and_payment(database: str) -> None:
    command.upgrade(Config("alembic.ini"), "head")
    seed(database)
    settings = app_settings(database)
    with TestClient(create_app(settings)) as client:
        assert client.get("/docs").status_code == 404
        assert client.get(f"/v1/accounts/{ACCOUNT}/charges").status_code == 401
        resident, refresh_token = login(client, "resident")
        other, _ = login(client, "other")
        representative, _ = login(client, "representative")
        accountant, _ = login(client, "accountant")
        response = client.post("/v1/sessions/refreshes", json={"refresh_token": refresh_token})
        assert response.status_code == 201, response.text
        assert (
            client.post("/v1/sessions/refreshes", json={"refresh_token": refresh_token}).status_code
            == 401
        )
        wrong_kind = {"Authorization": f"Bearer {response.json()['refresh_token']}"}
        assert client.get("/v1/accounts/current", headers=wrong_kind).status_code == 401

        wrong_house = client.post(f"/v1/accounts/{OTHER}/invitations", headers=representative)
        assert wrong_house.status_code == 404
        invitation = client.post(f"/v1/accounts/{ACCOUNT}/invitations", headers=representative)
        assert invitation.status_code == 201, invitation.text
        membership = {"code": invitation.json()["code"]}
        assert client.post("/v1/memberships", json=membership, headers=resident).status_code == 201
        assert client.post("/v1/memberships", json=membership, headers=other).status_code == 409

        charge_path = f"/v1/accounts/{ACCOUNT}/charges"
        assert client.post(charge_path, headers=resident, json=DEFAULT_DRAFT).status_code == 403
        assert (
            client.post(
                charge_path, headers=accountant, json={**DEFAULT_DRAFT, "role": "accountant"}
            ).status_code
            == 422
        )
        drafts = [
            client.post(charge_path, headers=accountant, json=DEFAULT_DRAFT) for _ in range(2)
        ]
        assert all(row.status_code == 201 for row in drafts), [row.text for row in drafts]

        def publish(draft_path: str) -> int:
            return int(client.post(draft_path + "/publications", headers=accountant).status_code)

        with ThreadPoolExecutor(max_workers=2) as executor:
            publications = list(executor.map(publish, [row.headers["Location"] for row in drafts]))
        assert sorted(publications) == [201, 409]
        published = client.get(charge_path, headers=resident, params={"period": "2026-11"})
        assert published.status_code == 200, published.text
        charge = published.json()[0]
        assert charge["lines"][0]["basis"] == "Счётчик"
        assert client.get(f"/v1/charges/{charge['id']}", headers=other).status_code == 404

        report = client.post(
            f"/v1/houses/{HOUSE}/expense-reports",
            headers=representative,
            json={"period": "2026-11", "categories": []},
        )
        assert report.status_code == 201, report.text
        assert (
            client.post(
                report.headers["Location"] + "/publications", headers=representative
            ).status_code
            == 201
        )
        assert client.get(report.headers["Location"], headers=resident).json()["amount_minor"] == 0

        offer = client.post(f"/v1/charges/{charge['id']}/payment-quotes", headers=resident)
        assert offer.status_code == 201, offer.text
        assert offer.json()["fee_minor"] == 300
        payload = {"quote_id": offer.json()["id"], "consent": True}
        headers = {**resident, "Idempotency-Key": "test-payment"}

        def pay(_: int) -> str:
            result = client.post("/v1/payment-attempts", headers=headers, json=payload)
            assert result.status_code == 202, result.text
            return str(result.json()["id"])

        with ThreadPoolExecutor(max_workers=8) as executor:
            attempts = list(executor.map(pay, range(100)))
        assert len(set(attempts)) == 1
        mismatched = client.post(
            "/v1/payment-attempts", headers=headers, json={**payload, "quote_id": str(uuid4())}
        )
        assert mismatched.status_code == 422
        event = json.dumps(
            {
                "event_id": "signed-test-event",
                "attempt_id": attempts[0],
                "amount_minor": 30300,
                "currency": "RUB",
                "status": "succeeded",
            }
        ).encode()
        signature = digest(PROVIDER_SECRET.encode(), event, "sha256").hex()
        assert client.post("/v1/provider-events", content=event).status_code == 401

        def notify(_: int) -> int:
            return int(
                client.post(
                    "/v1/provider-events",
                    content=event,
                    headers={"X-Provider-Signature": signature},
                ).status_code
            )

        with ThreadPoolExecutor(max_workers=8) as executor:
            assert set(executor.map(notify, range(100))) == {204}
        history = client.get(f"/v1/accounts/{ACCOUNT}/payment-attempts", headers=resident)
        assert history.status_code == 200, history.text
        assert [item["status"] for item in history.json()["items"]] == ["succeeded"]
        assert "charge_period" not in history.json()["items"][0]
        assert "recipient" not in history.json()["items"][0]
        details_path = f"/v1/accounts/{ACCOUNT}/payment-attempts?include_details=true"
        details = client.get(details_path, headers=resident)
        assert details.status_code == 200, details.text
        assert details.json()["items"] == [
            {**history.json()["items"][0], "charge_period": "2026-11", "recipient": "Учебная УО"}
        ]
        assert client.get(details_path, headers=other).status_code == 404
        assert (
            client.get(f"/v1/accounts/{ACCOUNT}/payment-attempts", headers=other).status_code == 404
        )

        for _ in range(6):
            client.post(
                "/v1/sessions", json={"email": "resident@example.test", "password": "wrong"}
            )
        rate_limited = client.post(
            "/v1/sessions", json={"email": "resident@example.test", "password": "wrong"}
        )
        assert rate_limited.status_code == 429
        assert int(rate_limited.headers["Retry-After"]) > 0
        assert rate_limited.json()["request_id"] == rate_limited.headers["X-Request-Id"]

    with TestClient(create_app(settings)) as restarted:
        assert restarted.get(f"/v1/charges/{charge['id']}", headers=resident).status_code == 200
    with psycopg.connect(database) as db:
        assert db.execute("SELECT count(*) FROM provider_events").fetchone() == (1,)
