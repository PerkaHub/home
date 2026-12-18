from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from uuid import UUID, uuid4

import structlog
from opentelemetry.propagate import inject
from psycopg.types.json import Jsonb

from .database import Queries, Row
from .modules.billing.domain.models import ChargePublished

QUEUE_EVENT = """
    INSERT INTO event_outbox (id, kind, payload, request_id) VALUES (%s, %s, %s, %s)
"""
NEXT_EVENTS = """
    SELECT id, kind, payload, request_id FROM event_outbox WHERE published_at IS NULL
    ORDER BY created_at, id LIMIT 10 FOR UPDATE SKIP LOCKED
"""
MARK_SENT = "UPDATE event_outbox SET published_at = now() WHERE id = %s"
RECEIPT = """
    INSERT INTO event_receipts (consumer, event_id) VALUES (%s, %s)
    ON CONFLICT DO NOTHING RETURNING event_id
"""
NOTIFICATION = """
    INSERT INTO resident_notifications (event_id, kind, subject_id) VALUES (%s, %s, %s)
"""


@dataclass(frozen=True)
class Event:
    id: UUID
    kind: str
    subject_id: UUID
    request_id: str | None
    house_id: UUID | None = None
    period: str | None = None
    traceparent: str | None = None

    def encode(self) -> bytes:
        return json.dumps(asdict(self), default=str).encode()

    @classmethod
    def decode(cls, data: bytes) -> Event:
        value = json.loads(data)
        return cls(
            UUID(str(value["id"])),
            str(value["kind"]),
            UUID(str(value["subject_id"])),
            value["request_id"],
            UUID(str(value["house_id"])) if value.get("house_id") else None,
            value.get("period"),
            value.get("traceparent"),
        )


def from_outbox(row: Row) -> Event:
    payload = row["payload"]
    return Event(
        row["id"],
        row["kind"],
        UUID(payload["subject_id"]),
        row["request_id"],
        UUID(payload["house_id"]) if payload.get("house_id") else None,
        payload.get("period"),
        payload.get("traceparent"),
    )


def queue_event(
    db: Queries,
    kind: str,
    subject_id: UUID,
    house_id: UUID | None = None,
    period: str | None = None,
) -> None:
    request_id = structlog.contextvars.get_contextvars().get("request_id")
    carrier: dict[str, str] = {}
    inject(carrier)
    payload = {
        "traceparent": carrier.get("traceparent"),
        "subject_id": str(subject_id),
        "house_id": str(house_id) if house_id is not None else None,
        "period": period,
    }
    db.execute(QUEUE_EVENT, uuid4(), kind, Jsonb(payload), request_id)


def queue_charge(db: Queries, event: ChargePublished) -> None:
    queue_event(db, "charge.published", event.charge_id, period=event.period.value)
