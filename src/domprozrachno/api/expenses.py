from datetime import date
from typing import Annotated, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from psycopg.types.json import Jsonb
from pydantic import Field, StringConstraints

from ..audit import record
from ..database import Row
from ..events import queue_event
from ..modules.access.storage import AccessRepository
from ..modules.transparency.storage import CREATE_REPORT, GET_REPORT, LIST_REPORTS, PUBLISH_REPORT
from ..report_cache import ReportCache
from .access import Input
from .billing import Period, parse_period
from .failures import conflict, missing
from .security import CurrentActor, TransactionScope, require_role

router = APIRouter(prefix="/v1")


class Category(Input):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    amount_minor: int = Field(ge=0, le=100_000_000)


class ReportInput(Input):
    period: Annotated[str, StringConstraints(min_length=7, max_length=7)]
    categories: list[Category] = Field(max_length=100)


@router.post("/houses/{house_id}/expense-reports", status_code=201)
def create_report(
    house_id: UUID, body: ReportInput, actor: CurrentActor, tx: TransactionScope, response: Response
) -> Row:
    require_role(actor, "representative")
    report_id = uuid4()
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_house(house_id):
            raise missing()
        result = db.one(
            CREATE_REPORT,
            report_id,
            house_id,
            actor.user_id,
            parse_period(body.period),
            sum(item.amount_minor for item in body.categories),
            Jsonb([item.model_dump() for item in body.categories]),
        )
        assert result is not None
    response.headers["Location"] = f"/v1/expense-reports/{report_id}"
    return result


@router.post("/expense-reports/{report_id}/publications", status_code=201)
def publish_report(
    report_id: UUID, actor: CurrentActor, tx: TransactionScope, response: Response
) -> Row:
    require_role(actor, "representative")
    with tx.open() as db:
        report = db.one(GET_REPORT, report_id)
        if not report or not AccessRepository(db, actor).allows_house(report["house_id"]):
            raise missing()
        result = db.one(PUBLISH_REPORT, report_id)
        if not result:
            raise conflict("already_published", "Отчёт уже опубликован.")
        queue_event(db, "report.published", report_id, report["house_id"], report["period"])
        record(db, "report.published", report_id, actor.user_id)
    response.headers["Location"] = f"/v1/expense-reports/{report_id}"
    return result


@router.get("/expense-reports/{report_id}")
def get_report(report_id: UUID, actor: CurrentActor, tx: TransactionScope) -> Row:
    require_role(actor, "resident", "representative")
    with tx.open() as db:
        report = db.one(GET_REPORT, report_id)
        if not report or not AccessRepository(db, actor).allows_house(report["house_id"]):
            raise missing()
        if actor.role == "resident" and report["published_at"] is None:
            raise missing()
        return report


@router.get("/houses/{house_id}/expense-reports")
def list_reports(
    house_id: UUID,
    actor: CurrentActor,
    tx: TransactionScope,
    request: Request,
    period: Period = None,
) -> list[Row]:
    require_role(actor, "resident", "representative")
    parsed: date | None = parse_period(period) if period is not None else None
    with tx.open() as db:
        if not AccessRepository(db, actor).allows_house(house_id):
            raise missing()
        cache = cast(ReportCache | None, request.app.state.report_cache)
        if cache is not None:
            existing = cache.read(house_id, period)
            if existing is not None:
                return existing
        reports = db.all(LIST_REPORTS, house_id, parsed, parsed)
    if cache is not None:
        cache.write(house_id, period, reports)
    return reports
