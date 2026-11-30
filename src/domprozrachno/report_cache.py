import json
from datetime import date, datetime
from uuid import UUID

import structlog
from redis import Redis
from redis.exceptions import RedisError

from .database import Row

log = structlog.get_logger("domprozrachno")


def serialize(value: date | datetime | UUID) -> str:
    return str(value) if isinstance(value, UUID) else value.isoformat()


class ReportCache:
    def __init__(self, url: str, ttl: int) -> None:
        self.client = Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=0.3,
            socket_connect_timeout=0.3,
        )
        self.ttl = ttl

    def key(self, house_id: UUID, period: str | None) -> str:
        return f"reports:{house_id}:{period or 'all'}"

    def read(self, house_id: UUID, period: str | None) -> list[Row] | None:
        try:
            payload = self.client.get(self.key(house_id, period))
            if isinstance(payload, str):
                result: list[Row] = json.loads(payload)
                return result
        except (RedisError, ValueError):
            log.warning("report_cache_unavailable")
        return None

    def write(self, house_id: UUID, period: str | None, reports: list[Row]) -> None:
        try:
            self.client.setex(
                self.key(house_id, period), self.ttl, json.dumps(reports, default=serialize)
            )
        except RedisError:
            log.warning("report_cache_unavailable")

    def invalidate(self, house_id: UUID, period: str | None) -> None:
        self.client.delete(self.key(house_id, None), self.key(house_id, period))
