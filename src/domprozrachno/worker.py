import math
import random
import signal
from datetime import UTC, datetime
from threading import Event as StopEvent
from typing import Any

import pika
import structlog
from opentelemetry.propagate import extract
from opentelemetry.trace import Tracer
from redis.exceptions import RedisError

from .config import get_settings
from .database import StorageUnavailable, Transaction, make_pool
from .events import MARK_SENT, NEXT_EVENTS, NOTIFICATION, RECEIPT, Event, from_outbox
from .logging import configure_logging
from .report_cache import ReportCache
from .telemetry import Telemetry

EXCHANGE = "property.events"
CONSUMERS = {
    "notifications": ("charge.published", "report.published"),
    "cache": ("report.published",),
}
log = structlog.get_logger("domprozrachno")


def declare(channel: Any) -> None:
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    for name, topics in CONSUMERS.items():
        channel.queue_declare(name, durable=True)
        channel.queue_declare(name + ".failed", durable=True)
        channel.queue_declare(
            name + ".retry",
            durable=True,
            arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": name},
        )
        for topic in topics:
            channel.queue_bind(name, EXCHANGE, topic)
    channel.confirm_delivery()


def relay(tx: Transaction, channel: Any) -> None:
    with tx.open() as db:
        for row in db.all(NEXT_EVENTS):
            event = from_outbox(row)
            channel.basic_publish(
                EXCHANGE,
                event.kind,
                event.encode(),
                pika.BasicProperties(
                    delivery_mode=2, content_type="application/json", message_id=str(event.id)
                ),
                mandatory=True,
            )
            db.execute(MARK_SENT, event.id)


def process(tx: Transaction, cache: ReportCache, consumer: str, event: Event) -> None:
    if event.kind not in CONSUMERS[consumer]:
        return
    with tx.open() as db:
        if not db.one(RECEIPT, consumer, event.id):
            return
        if consumer == "cache":
            if event.house_id is None:
                raise ValueError("В событии отсутствует дом.")
            cache.invalidate(event.house_id, event.period)
        else:
            db.execute(NOTIFICATION, event.id, event.kind, event.subject_id)


def consume(
    tx: Transaction, cache: ReportCache, channel: Any, queue: str, limit: int, tracer: Tracer
) -> None:
    method, properties, body = channel.basic_get(queue, auto_ack=False)
    if method is None:
        return
    attempt = (properties.headers or {}).get("attempt", 1)
    if type(attempt) is not int or attempt < 1:
        attempt = 1
    try:
        event = Event.decode(body)
        carrier = {"traceparent": event.traceparent} if event.traceparent else {}
        with tracer.start_as_current_span(
            "rabbitmq.consume",
            context=extract(carrier),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            span.set_attribute("messaging.system", "rabbitmq")
            span.set_attribute("messaging.destination.name", queue)
            trace_id = f"{span.get_span_context().trace_id:032x}"
            with structlog.contextvars.bound_contextvars(
                request_id=event.request_id, trace_id=trace_id
            ):
                process(tx, cache, queue, event)
    except Exception as error:
        temporary = isinstance(error, (StorageUnavailable, RedisError))
        retry = temporary and attempt < limit
        target = queue + (".retry" if retry else ".failed")
        delay = str(math.ceil((2**attempt + random.random()) * 1000)) if retry else None
        channel.basic_publish(
            "",
            target,
            body,
            pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
                expiration=delay,
                headers={
                    "attempt": attempt + int(retry),
                    "failed_at": datetime.now(UTC).isoformat(),
                    "reason": type(error).__name__,
                    "failure_kind": "temporary" if temporary else "permanent",
                },
            ),
            mandatory=True,
        )
        log.warning("event_retry" if retry else "event_failed", consumer=queue, attempt=attempt)
    channel.basic_ack(method.delivery_tag)


def connect(url: str) -> Any:
    config = pika.URLParameters(url)
    config.socket_timeout = 2
    config.blocked_connection_timeout = 3
    config.stack_timeout = 4
    return pika.BlockingConnection(config)


def worker() -> None:
    settings = get_settings()
    if settings.broker_url is None or settings.cache_url is None:
        raise SystemExit("Задайте BROKER_URL и CACHE_URL для обработчика событий.")
    configure_logging(settings.log_level)
    stop = StopEvent()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    pool = make_pool(str(settings.database_url))
    cache = ReportCache(settings.cache_url, settings.report_cache_ttl)
    telemetry = Telemetry(settings)
    try:
        pool.open(wait=True, timeout=8)
        tx = Transaction(pool)
        while not stop.is_set():
            connection = None
            try:
                connection = connect(settings.broker_url)
                channel = connection.channel()
                declare(channel)
                while not stop.is_set():
                    relay(tx, channel)
                    for queue in CONSUMERS:
                        consume(
                            tx, cache, channel, queue, settings.event_retry_limit, telemetry.tracer
                        )
                    connection.process_data_events(time_limit=0)
                    stop.wait(0.5)
            except (pika.exceptions.AMQPError, OSError, StorageUnavailable):
                log.warning("event_transport_unavailable")
                stop.wait(1)
            finally:
                if connection is not None and connection.is_open:
                    try:
                        connection.close()
                    except pika.exceptions.AMQPError:
                        pass
    finally:
        cache.client.close()
        pool.close()
        telemetry.provider.shutdown()


if __name__ == "__main__":
    worker()
