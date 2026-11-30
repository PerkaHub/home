import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

ACCOUNT = "00000000-0000-4000-8000-000000000001"
HOUSE = "00000000-0000-4000-8000-000000000011"


class Demo:
    def __init__(self, client: httpx.Client, password: str) -> None:
        self.client = client
        self.password = password

    def login(self, name: str) -> dict[str, str]:
        result = self.client.post(
            "/v1/sessions",
            json={"email": f"{name}@example.test", "password": self.password},
        )
        result.raise_for_status()
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    def create(self, route: str, headers: dict[str, str], payload: object = None) -> Any:
        result = self.client.post(route, headers=headers, json=payload)
        result.raise_for_status()
        return result.json()

    def bind(self, resident: dict[str, str], representative: dict[str, str]) -> None:
        result = self.client.get("/v1/accounts/current", headers=resident)
        if result.status_code == 404:
            invite = self.create(f"/v1/accounts/{ACCOUNT}/invitations", representative)
            self.create("/v1/memberships", resident, {"code": invite["code"]})
        else:
            result.raise_for_status()

    def seed_charge(
        self, period: str, resident: dict[str, str], accountant: dict[str, str]
    ) -> None:
        route = f"/v1/accounts/{ACCOUNT}/charges"
        existing = self.client.get(route, params={"period": period}, headers=resident)
        existing.raise_for_status()
        if not existing.json():
            created = self.create(
                route,
                accountant,
                {
                    "period": period,
                    "amount_minor": 30000,
                    "lines": [{"service": "Вода", "basis": "Счётчик", "amount_minor": 30000}],
                },
            )
            self.create(f"/v1/charges/{created['id']}/publications", accountant)
        confirmed = self.client.get(route, params={"period": period}, headers=resident)
        confirmed.raise_for_status()
        if len(confirmed.json()) != 1:
            raise SystemExit("Учебное начисление для периода должно быть опубликовано.")


@contextmanager
def open_demo() -> Iterator[Demo]:
    with httpx.Client(
        base_url=os.environ.get("BASE_URL", "http://127.0.0.1:8080"), timeout=6
    ) as client:
        yield Demo(client, os.environ["LAB_DEMO_PASSWORD"])


if __name__ == "__main__":
    with open_demo() as demo:
        resident = demo.login("resident")
        representative = demo.login("representative")
        accountant = demo.login("accountant")
        demo.bind(resident, representative)
        demo.seed_charge(os.environ.get("LAB_PERIOD", "2026-11"), resident, accountant)
        print("Счёт привязан, начисление за учебный период опубликовано.")
