from datetime import date
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Query, Response

from ..audit import record
from ..events import queue_charge
from ..modules.access.storage import AccessRepository
from ..modules.billing.application.charges import ChargeService, DraftLine
from ..modules.billing.domain.models import ChargePublished
from ..modules.billing.infrastructure.adapters import log_publication
from ..modules.billing.infrastructure.postgres import PostgresChargeRepository
from ..telemetry import child_span
from .charge_schemas import ChargeDraftInput, ChargeResponse
from .charges import charge_response
from .dependencies import utc_now
from .failures import invalid, missing
from .security import CurrentActor, TransactionScope, require_role

router = APIRouter(prefix="/v1")
Period = Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


def parse_period(period: str) -> date:
    try:
        value = date.fromisoformat(period + "-01")
        if value.isoformat()[:7] != period:
            raise ValueError("Недопустимый формат.")
        return value
    except ValueError as error:
        raise invalid("invalid_period", "Укажите месяц в формате ГГГГ-ММ.") from error


@router.post("/accounts/{account_id}/charges", status_code=201)
def create_charge(
    account_id: UUID,
    body: ChargeDraftInput,
    actor: CurrentActor,
    tx: TransactionScope,
    response: Response,
) -> ChargeResponse:
    require_role(actor, "accountant")
    lines = (DraftLine(line.service, line.basis, line.amount_minor) for line in body.lines)
    with tx.open() as db:
        service = ChargeService(
            PostgresChargeRepository(db),
            utc_now,
            uuid4,
            AccessRepository(db, actor).allows_account,
            log_publication,
        )
        charge = service.create_draft(account_id, body.period, body.amount_minor, lines)
    response.headers["Location"] = f"/v1/charges/{charge.id}"
    return charge_response(charge)


@router.post("/charges/{charge_id}/publications", status_code=201)
def publish_charge(
    charge_id: UUID, actor: CurrentActor, tx: TransactionScope, response: Response
) -> ChargeResponse:
    require_role(actor, "accountant")
    events: list[ChargePublished] = []
    with tx.open() as db:
        service = ChargeService(
            PostgresChargeRepository(db),
            utc_now,
            uuid4,
            AccessRepository(db, actor).allows_account,
            events.append,
        )
        with child_span("billing.publish"):
            charge = service.publish(charge_id)
        for event in events:
            queue_charge(db, event)
            record(db, "charge.published", event.charge_id, actor.user_id)
    for event in events:
        log_publication(event)
    response.headers["Location"] = f"/v1/charges/{charge_id}"
    return charge_response(charge)


@router.get("/charges/{charge_id}")
def get_charge(charge_id: UUID, actor: CurrentActor, tx: TransactionScope) -> ChargeResponse:
    require_role(actor, "resident", "accountant")
    with tx.open() as db:
        service = ChargeService(
            PostgresChargeRepository(db),
            utc_now,
            uuid4,
            AccessRepository(db, actor).allows_account,
            log_publication,
        )
        return charge_response(service.read(charge_id))


@router.get("/accounts/{account_id}/charges")
def list_charges(
    account_id: UUID, actor: CurrentActor, tx: TransactionScope, period: Period = None
) -> list[ChargeResponse]:
    require_role(actor, "resident", "accountant")
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_account(account_id):
            raise missing()
        charges = PostgresChargeRepository(db).published(
            account_id,
            parse_period(period) if period else None,
        )
    return [charge_response(charge) for charge in charges]
