import asyncio
from collections.abc import Callable
from typing import cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..database import StorageUnavailable, Transaction
from ..report_cache import ReportCache
from ..telemetry import Telemetry
from ..worker import CONSUMERS, connect

router = APIRouter(include_in_schema=False)
OUTBOX_COUNT = "SELECT count(*) AS waiting FROM event_outbox WHERE published_at IS NULL"


def check_database(tx: Transaction, telemetry: Telemetry) -> None:
    stats = tx.pool.get_stats()
    telemetry.pool.set(stats["pool_size"] - stats["pool_available"])
    with tx.open() as db:
        if not db.one("SELECT 1"):
            raise StorageUnavailable("Нет ответа PostgreSQL.")
        count = db.one(OUTBOX_COUNT)
        if count:
            telemetry.queue.set(count["waiting"])


def check_broker(url: str, telemetry: Telemetry | None = None) -> None:
    connection = connect(url)
    try:
        if telemetry is not None:
            channel = connection.channel()
            for name in CONSUMERS:
                for suffix in ("", ".retry", ".failed"):
                    queue = name + suffix
                    result = channel.queue_declare(queue, passive=True)
                    telemetry.depth.labels(queue).set(result.method.message_count)
    finally:
        connection.close()


async def probe(function: Callable[..., object] | None, *args: object) -> str:
    if function is None:
        return "disabled"
    try:
        await asyncio.wait_for(run_in_threadpool(function, *args), timeout=1.2)
    except Exception:
        return "unavailable"
    return "ok"


@router.get("/ready")
async def readiness(request: Request) -> JSONResponse:
    state = request.app.state
    if state.draining:
        state.telemetry.ready.set(0)
        return JSONResponse({"status": "unavailable", "reason": "draining"}, status_code=503)
    tx = cast(Transaction | None, getattr(state, "transaction", None))
    settings = cast(Settings, state.settings)
    telemetry = cast(Telemetry, state.telemetry)
    cache = cast(ReportCache | None, state.report_cache)
    database, redis, rabbitmq = await asyncio.gather(
        probe(check_database, tx, telemetry) if tx is not None else probe(None),
        probe(cache.client.ping) if cache is not None else probe(None),
        probe(check_broker, settings.broker_url) if settings.broker_url else probe(None),
    )
    checks = {"postgres": database, "redis": redis, "rabbitmq": rabbitmq}
    if database == "unavailable":
        status, code = "unavailable", 503
    elif "unavailable" in checks.values():
        status, code = "degraded", 200
    else:
        status, code = "ok", 200
    telemetry.ready.set(code == 200)
    return JSONResponse({"status": status, "dependencies": checks}, status_code=code)


@router.get("/metrics")
async def metrics(request: Request) -> Response:
    state = request.app.state
    telemetry = cast(Telemetry, state.telemetry)
    tx = getattr(state, "transaction", None)
    if tx is not None:
        database, _ = await asyncio.gather(
            probe(check_database, tx, telemetry),
            probe(check_broker, state.settings.broker_url, telemetry)
            if state.settings.broker_url
            else probe(None),
        )
        telemetry.ready.set(database == "ok" and not state.draining)
    return Response(generate_latest(telemetry.registry), media_type=CONTENT_TYPE_LATEST)
