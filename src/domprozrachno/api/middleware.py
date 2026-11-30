import re
from http import HTTPStatus
from time import perf_counter
from typing import cast
from uuid import uuid4

import structlog
from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from ..telemetry import ACTIVE_TRACER, Telemetry
from .problems import problem

log = structlog.get_logger("domprozrachno")
REQUEST_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    supplied = request.headers.get("X-Request-Id", "")
    request_id = supplied if REQUEST_ID.fullmatch(supplied) else str(uuid4())
    request.state.request_id = request_id

    started = perf_counter()
    telemetry = cast(Telemetry, request.app.state.telemetry)
    method = request.method if request.method in METHODS else "OTHER"
    with telemetry.tracer.start_as_current_span("http.request") as span:
        span_context = span.get_span_context()
        trace_id = f"{span_context.trace_id:032x}" if span_context.is_valid else None
        with structlog.contextvars.bound_contextvars(request_id=request_id, trace_id=trace_id):
            token = ACTIVE_TRACER.set(telemetry.tracer)
            try:
                response = await run_request(request, call_next, request_id, started)
            finally:
                ACTIVE_TRACER.reset(token)
        route = getattr(request.scope.get("route"), "path", "unmatched")
        span.set_attribute("http.route", route)
        span.set_attribute("http.request.method", method)
        span.set_attribute("http.response.status_code", response.status_code)
        if route not in ("/metrics", "/health", "/ready"):
            telemetry.observe(route, method, response.status_code, perf_counter() - started)
    return response


async def run_request(
    request: Request,
    call_next: RequestResponseEndpoint,
    request_id: str,
    started: float,
) -> Response:
    try:
        if await bounded_body(request):
            response = await call_next(request)
        else:
            response = problem(
                request,
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "request_too_large",
                "Размер запроса превышает 64 КБ.",
            )
    except Exception:
        log.error("request_failed")
        response = problem(
            request, HTTPStatus.INTERNAL_SERVER_ERROR, "server_error", "Внутренняя ошибка сервиса."
        )
    response.headers["X-Request-Id"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path != "/docs":
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    route = request.scope.get("route")
    log.info(
        "request_handled",
        method=request.method if request.method in METHODS else "OTHER",
        route=getattr(route, "path", None),
        status_code=response.status_code,
        duration_ms=round((perf_counter() - started) * 1000, 2),
    )
    return response


async def bounded_body(request: Request) -> bool:
    length = request.headers.get("Content-Length", "")
    if length.isascii() and length.isdecimal() and (len(length) > 5 or int(length) > 65536):
        return False
    if request.method not in ("POST", "PUT", "PATCH"):
        return True
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 65536:
            return False
        body.extend(chunk)
    # Starlette передаёт кеш тела следующему слою middleware.
    request._body = bytes(body)
    return True
