import json
from pathlib import Path

from fastapi.routing import APIRoute

from domprozrachno.api import access, billing, expenses, payments

SPEC = Path("docs/api/openapi.yaml")


def test_routes_match_contract_with_examples() -> None:
    contract = json.loads(SPEC.read_text(encoding="utf-8"))
    resource_routers = (access.router, billing.router, expenses.router, payments.router)
    actual = {
        (route.path, method.lower())
        for router in resource_routers
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods or ()
    }
    expected = {
        (path, method) for path, operations in contract["paths"].items() for method in operations
    }
    assert actual == expected
    for operations in contract["paths"].values():
        for operation in operations.values():
            if "requestBody" in operation:
                assert "example" in operation["requestBody"]["content"]["application/json"]
            for status, response in operation["responses"].items():
                if "content" in response and status.startswith("2"):
                    assert "example" in response["content"]["application/json"]
            if operation["security"]:
                assert "401" in operation["responses"]
