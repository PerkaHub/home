import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware

from .api import access, billing, expenses, payments, readiness
from .api.charges import charge_problem
from .api.charges import router as charges_router
from .api.dependencies import build_charge_service
from .api.failures import APIError, api_problem
from .api.middleware import log_request
from .api.problems import problem
from .api.security import LoginLimit, SharedLoginLimit, Tokens
from .api.system import router as system_router
from .config import Settings, get_settings
from .database import StorageUnavailable, Transaction, WriteConflict, make_pool
from .logging import configure_logging
from .modules.billing.domain.errors import ChargeError
from .report_cache import ReportCache
from .telemetry import Telemetry


def create_app(settings: Settings | None = None, *, use_database: bool = True) -> FastAPI:
    settings = settings if settings is not None else get_settings()
    configure_logging(settings.log_level)
    pool = make_pool(str(settings.database_url)) if use_database else None
    telemetry = Telemetry(settings)
    cache = (
        ReportCache(settings.cache_url, settings.report_cache_ttl) if settings.cache_url else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if pool is not None:
            await run_in_threadpool(pool.open, True, 8)
        try:
            yield
        finally:
            if pool is not None:
                await run_in_threadpool(pool.close)
            if cache is not None:
                await run_in_threadpool(cache.client.close)
            await run_in_threadpool(telemetry.provider.shutdown)

    development = settings.app_env == "development"
    app = FastAPI(
        title="ДомПрозрачно",
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if development else None,
        openapi_url="/openapi.json" if development else None,
        redoc_url=None,
        swagger_ui_parameters={"persistAuthorization": False},
    )
    app.state.settings = settings
    app.state.draining = False
    app.state.telemetry = telemetry
    app.state.report_cache = cache
    if settings.cors_origins:
        if "*" in settings.cors_origins:
            raise ValueError("Перечислите разрешённые источники CORS.")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["*"],
            expose_headers=["Location", "X-Request-Id", "Retry-After"],
        )
    app.middleware("http")(log_request)
    app.include_router(system_router)
    app.include_router(readiness.router)
    if pool is not None:
        app.state.transaction = Transaction(pool)
        app.state.tokens = Tokens(settings.required_secret("jwt_secret"))
        settings.required_secret("provider_secret")
        settings.required_secret("scheduler_secret")
        app.state.login_limit = SharedLoginLimit(cache) if cache is not None else LoginLimit()
        for router in (access.router, billing.router, expenses.router, payments.router):
            app.include_router(router)

        if development:
            app.openapi_schema = json.loads(
                Path("docs/api/openapi.yaml").read_text(encoding="utf-8")
            )
    else:
        app.state.charge_service = build_charge_service(settings)
        app.include_router(charges_router)

    app.add_exception_handler(APIError, api_problem)

    @app.exception_handler(StorageUnavailable)
    async def storage_unavailable(request: Request, error: StorageUnavailable) -> JSONResponse:
        return problem(request, HTTPStatus.SERVICE_UNAVAILABLE, "storage_unavailable", str(error))

    @app.exception_handler(WriteConflict)
    async def unique_conflict(request: Request, error: WriteConflict) -> JSONResponse:
        return problem(request, HTTPStatus.CONFLICT, "write_conflict", str(error))

    app.add_exception_handler(ChargeError, charge_problem)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        issues = []
        for issue in error.errors():
            location = issue["loc"]
            if issue["type"] == "extra_forbidden":
                location = location[:-1]
            pointer = "".join(f"/{part}" for part in location)
            issues.append({"pointer": pointer, "detail": issue["type"]})
        return problem(
            request,
            HTTPStatus.UNPROCESSABLE_ENTITY,
            "invalid_request",
            "Request data failed validation.",
            errors=issues,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        status = HTTPStatus(error.status_code)
        return problem(request, status, status.name.lower(), status.phrase, headers=error.headers)

    return app
