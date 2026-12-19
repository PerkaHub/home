from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_request_size_limit_keeps_correlation(client: TestClient) -> None:
    rejected = client.post(
        "/v1/accounts/00000000-0000-4000-8000-000000000001/charges",
        content=b"a" * 65_537,
        headers={"X-Request-Id": "oversize"},
    )
    assert rejected.status_code == 413
    assert rejected.json()["request_id"] == rejected.headers["X-Request-Id"] == "oversize"
    assert rejected.headers["X-Content-Type-Options"] == "nosniff"


def test_cardinality_uses_route_templates(client: TestClient) -> None:
    for number in range(1, 13):
        assert client.get(f"/v1/charges/{UUID(int=number)}").status_code == 404
    output = client.get("/metrics").text
    assert output.count('dom_http_requests_total{group="4xx",method="GET"') == 1
    assert 'route="/v1/charges/{charge_id}"} 12.0' in output
    assert str(UUID(int=12)) not in output


def test_draining_affects_readiness_only(app: FastAPI, client: TestClient) -> None:
    app.state.draining = True
    assert client.get("/ready").status_code == 503
    assert client.get("/health").json() == {"status": "ok"}


def test_database_password_is_omitted_from_repr(app: FastAPI) -> None:
    settings = app.state.settings.model_copy(
        update={
            "broker_url": "amqp://test:hidden-broker@broker/",
            "cache_url": "redis://:hidden-cache@cache/",
        }
    )
    for secret in ("unused", "hidden-broker", "hidden-cache"):
        assert secret not in repr(settings)


def test_read_write_latency_is_separate(client: TestClient) -> None:
    client.get("/v1/charges/invalid")
    client.post("/v1/charges/invalid/publications")
    rows = [
        s
        for s in client.get("/metrics").text.splitlines()
        if s.startswith("dom_http_duration_seconds_bucket") and 'le="0.5"' in s
    ]
    assert any('method="GET"' in s for s in rows)
    assert any('method="POST"' in s for s in rows)
