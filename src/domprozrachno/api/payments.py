from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest, digest
from http import HTTPStatus
from typing import Annotated, Literal, cast
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import Field, ValidationError

from ..audit import record
from ..config import Settings
from ..database import Row
from ..modules.access.storage import AccessRepository
from ..modules.billing.infrastructure import payment_queries as sql
from .access import Input
from .failures import APIError, conflict, invalid, missing, unauthorized
from .security import CurrentActor, TransactionScope, require_role

router = APIRouter()
log = structlog.get_logger("domprozrachno")
CURSOR_LIMIT = 128


class AttemptInput(Input):
    quote_id: UUID = Field(strict=False)
    consent: bool


class ProviderEvent(Input):
    event_id: str = Field(min_length=1, max_length=128)
    attempt_id: UUID = Field(strict=False)
    amount_minor: int = Field(ge=1)
    currency: Literal["RUB"]
    status: Literal["succeeded", "rejected"]


def settings_for(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def encode_cursor(row: Row) -> str:
    return urlsafe_b64encode(f"{row['created_at'].isoformat()}|{row['id']}".encode()).decode()


def decode_cursor(cursor: str | None) -> tuple[datetime | None, UUID | None]:
    if cursor is None:
        return None, None
    try:
        instant, key = urlsafe_b64decode(cursor).decode().split("|")
        moment = datetime.fromisoformat(instant)
        if moment.tzinfo is None:
            raise ValueError("Нужен часовой пояс.")
        parsed = UUID(key)
        if encode_cursor({"created_at": moment, "id": parsed}) != cursor:
            raise ValueError("Некорректная запись курсора.")
        return moment, parsed
    except (Base64Error, UnicodeError, ValueError) as exc:
        raise invalid("invalid_cursor", "Курсор истории недействителен.") from exc


@router.post("/v1/charges/{charge_id}/payment-quotes", status_code=201)
def quote(charge_id: UUID, actor: CurrentActor, tx: TransactionScope, response: Response) -> Row:
    require_role(actor, "resident")
    quote_id = uuid4()
    with tx.open() as db:
        charge = db.one(sql.CHARGE_TO_PAY, charge_id)
        if not charge or not AccessRepository(db, actor).allows_account(charge["account_id"]):
            raise missing()
        if db.one(sql.ACTIVE_ATTEMPT, charge_id):
            raise conflict("active_payment", "У начисления уже есть действующая попытка.")
        amount = charge["amount_minor"]
        result = db.one(
            sql.ISSUE_QUOTE,
            quote_id,
            charge_id,
            actor.user_id,
            amount,
            (amount + 50) // 100,
            charge["recipient"],
        )
        assert result is not None
    response.headers["Location"] = f"/v1/charges/{charge_id}/payment-quotes/{quote_id}"
    return result


@router.post("/v1/payment-attempts", status_code=202)
def attempt(
    body: AttemptInput,
    actor: CurrentActor,
    tx: TransactionScope,
    response: Response,
    request: Request,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
) -> Row:
    require_role(actor, "resident")
    if not body.consent:
        raise invalid("consent_required", "Для оплаты нужно подтвердить условия.")
    with tx.open() as db:
        db.execute(sql.LOCK_KEY, f"{actor.user_id}:{key}")
        previous = db.one(sql.KEY_ATTEMPT, actor.user_id, key)
        if previous:
            if previous.pop("quote_id") != body.quote_id:
                raise invalid("idempotency_mismatch", "Ключ уже использован с другими условиями.")
            response.status_code = 202 if previous["status"] in ("created", "pending") else 200
            return previous
        quoted = db.one(sql.READ_QUOTE, body.quote_id, actor.user_id)
        if not quoted or not AccessRepository(db, actor).allows_account(quoted["account_id"]):
            raise missing()
        if not quoted["active"] or quoted["recipient"] != quoted["current_recipient"]:
            raise conflict("quote_expired", "Получите новое предложение и подтвердите условия.")
        if db.one(sql.ACTIVE_ATTEMPT, quoted["charge_id"]):
            raise conflict("active_payment", "У начисления уже есть действующая попытка.")
        attempt_id = uuid4()
        db.execute(
            sql.CREATE_ATTEMPT,
            attempt_id,
            body.quote_id,
            quoted["charge_id"],
            quoted["account_id"],
            actor.user_id,
            key,
        )
    # Сначала сохраняется поручение. Сетевой шаг не удерживает транзакцию.
    payment_base = settings_for(request).sandbox_checkout_url
    payment_url = f"{str(payment_base).rstrip('/')}/{attempt_id}" if payment_base else None
    with tx.open() as db:
        db.execute(sql.SET_PENDING, payment_url, attempt_id)
        result = db.one(sql.FIND_ATTEMPT, attempt_id)
        assert result is not None
    if payment_url:
        response.status_code = 201
        response.headers["Location"] = f"/v1/payment-attempts/{attempt_id}"
    log.info("payment_started", state=result["status"])
    return result


@router.get("/v1/payment-attempts/{attempt_id}")
def read_attempt(attempt_id: UUID, actor: CurrentActor, tx: TransactionScope) -> Row:
    require_role(actor, "resident")
    with tx.open() as db:
        result = db.one(sql.OWN_ATTEMPT, attempt_id, actor.user_id)
        if not result or not AccessRepository(db, actor).allows_account(result["account_id"]):
            raise missing()
        return result


@router.get("/v1/accounts/{account_id}/payment-attempts")
def history(
    account_id: UUID,
    actor: CurrentActor,
    tx: TransactionScope,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=CURSOR_LIMIT)] = None,
    include_details: bool = False,
) -> Row:
    require_role(actor, "resident")
    instant, tail = decode_cursor(cursor)
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_account(account_id):
            raise missing()
        rows = db.all(
            sql.LIST_ATTEMPTS_WITH_DETAILS if include_details else sql.LIST_ATTEMPTS,
            actor.user_id,
            account_id,
            instant,
            instant,
            tail,
            limit + 1,
        )
    return {
        "items": rows[:limit],
        "next_cursor": encode_cursor(rows[limit - 1]) if len(rows) > limit else None,
    }


@router.post("/v1/provider-events", status_code=204)
async def provider_event(request: Request, tx: TransactionScope) -> Response:
    settings = settings_for(request)
    data = bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data) > 16_384:
            raise APIError(HTTPStatus.BAD_REQUEST, "invalid_body", "Событие слишком велико.")
    signature = request.headers.get("X-Provider-Signature", "")
    expected = digest(settings.required_secret("provider_secret").encode(), data, "sha256").hex()
    if not compare_digest(signature.encode(), expected.encode()):
        raise unauthorized()
    try:
        event = ProviderEvent.model_validate_json(data)
    except ValidationError as error:
        if error.errors(include_input=False)[0]["type"] == "json_invalid":
            raise APIError(
                HTTPStatus.BAD_REQUEST, "invalid_json", "Сообщение не является JSON."
            ) from error
        raise invalid("invalid_event", "Поля события недействительны.") from error
    from starlette.concurrency import run_in_threadpool

    await run_in_threadpool(apply_provider_event, tx, event)
    return Response(status_code=204)


def apply_provider_event(tx: TransactionScope, event: ProviderEvent) -> None:
    payload_hash = sha256(event.model_dump_json().encode()).hexdigest()
    with tx.open() as db:
        saved = db.one(sql.EVENT_ATTEMPT, event.attempt_id)
        if not saved:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE, "event_unmatched", "Попытка ещё не найдена."
            )
        if not db.one(sql.STORE_EVENT, event.event_id, event.attempt_id, payload_hash):
            known = db.one(sql.FIND_EVENT, event.event_id)
            if known and known["payload_hash"] != payload_hash:
                log.warning("provider_event_conflict")
                raise conflict("provider_event_mismatch", "Содержимое события изменилось.")
            return
        if event.amount_minor != saved["total_minor"]:
            log.warning("provider_amount_mismatch")
            raise invalid("provider_amount_mismatch", "Сумма события не совпадает с предложением.")
        db.execute(sql.FINISH_ATTEMPT, event.status, event.attempt_id)
        record(db, "payment." + event.status, event.attempt_id)
        log.info("provider_event_accepted", state=event.status)


@router.post("/internal/reconciliations", status_code=202)
def reconcile(request: Request, tx: TransactionScope) -> dict[str, int]:
    supplied = request.headers.get("X-Scheduler-Key", "").encode()
    if not compare_digest(
        supplied, settings_for(request).required_secret("scheduler_secret").encode()
    ):
        raise unauthorized()
    with tx.open() as db:
        result = db.all(sql.RECONCILE)
    if result:
        log.warning("payment_reconciliation_required", count=len(result))
    return {"checked": len(result)}
