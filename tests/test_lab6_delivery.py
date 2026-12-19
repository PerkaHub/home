import os
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import pytest
from opentelemetry.trace import get_tracer
from redis.exceptions import ConnectionError as CacheError

from domprozrachno.database import Transaction, make_pool
from domprozrachno.events import Event, queue_event
from domprozrachno.report_cache import ReportCache
from domprozrachno.worker import connect, consume, declare, relay


@pytest.mark.skipif(os.getenv("LAB6_INTEGRATION") != "1", reason="Нужен стенд compose.test.yaml")
def test_delivery() -> None:
    pool = make_pool("postgresql://domprozrachno:local-only@127.0.0.1:35432/domprozrachno")
    cache = ReportCache("redis://127.0.0.1:36379/0", 10)
    broker = connect("amqp://lab:local-broker-only@127.0.0.1:35672/")
    house, report = uuid4(), uuid4()
    period = "2026-11"
    pool.open(wait=True)
    tracer = get_tracer("test.delivery")
    try:
        tx = Transaction(pool)
        channel = broker.channel()
        declare(channel)
        with tx.open() as db:
            queue_event(db, "report.published", report, house, period)
            relay(tx, channel)
            assert channel.basic_get("notifications")[0] is None
        relay(tx, channel)
        method, _, body = channel.basic_get("notifications")
        assert Event.decode(body).subject_id == report
        channel.close()  # Потеря соединения до подтверждения возвращает сообщение в очередь.
        channel = broker.channel()
        declare(channel)
        consume(tx, cache, channel, "notifications", 3, tracer)
        channel.basic_publish("", "notifications", body)
        consume(tx, cache, channel, "notifications", 3, tracer)
        with tx.open() as db:
            assert db.one(
                "SELECT count(*) AS n FROM resident_notifications WHERE subject_id=%s", report
            ) == {"n": 1}

        assert cache.read(house, period) is None
        for key in (None, period):
            cache.write(house, key, [])
            assert cache.read(house, key) == []
        with patch.object(cache, "invalidate", side_effect=CacheError()):
            consume(tx, cache, channel, "cache", 3, tracer)
        assert cache.read(house, period) == []
        deadline = monotonic() + 6
        while monotonic() < deadline and cache.read(house, period) is not None:
            broker.process_data_events(time_limit=0.1)
            consume(tx, cache, channel, "cache", 3, tracer)
        assert cache.read(house, period) is None
        assert cache.read(house, None) is None
        channel.basic_publish("", "cache", b"invalid")
        consume(tx, cache, channel, "cache", 3, tracer)
        _, properties, failed = channel.basic_get("cache.failed", auto_ack=True)
        assert failed == b"invalid"
        assert properties.headers["failure_kind"] == "permanent"
    finally:
        broker.close()
        cache.client.close()
        pool.close()
