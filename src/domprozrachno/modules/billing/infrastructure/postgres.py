from datetime import date
from uuid import UUID

from psycopg.errors import UniqueViolation

from ....database import Queries, Row
from ..domain.errors import AlreadyPublished, ChargeNotFound, PeriodAlreadyPublished
from ..domain.models import BillingPeriod, Charge, ChargeLine, Money

INSERT_CHARGE = """
    INSERT INTO charges (id, account_id, period, amount_minor, created_at)
    VALUES (%s, %s, %s, %s, %s)
"""
INSERT_LINE = """
    INSERT INTO charge_lines (id, charge_id, position, service, calculation_basis, amount_minor)
    VALUES (%s, %s, %s, %s, %s, %s)
"""
SELECT_CHARGE = "SELECT * FROM charges WHERE id = %s"
SELECT_LINES = """
    SELECT * FROM charge_lines WHERE charge_id = ANY(%s) ORDER BY charge_id, position
"""
SELECT_PUBLISHED = """
    SELECT * FROM charges
    WHERE account_id = %s AND published_at IS NOT NULL
        AND (%s::date IS NULL OR period = %s)
    ORDER BY period DESC
"""
PUBLISH_CHARGE = """
    UPDATE charges SET published_at = %s WHERE id = %s AND published_at IS NULL RETURNING id
"""


class PostgresChargeRepository:
    def __init__(self, queries: Queries) -> None:
        self.queries = queries

    def add(self, charge: Charge) -> None:
        self.queries.execute(
            INSERT_CHARGE,
            charge.id,
            charge.account_id,
            date.fromisoformat(charge.period.value + "-01"),
            charge.amount.amount_minor,
            charge.created_at,
        )
        self.queries.many(
            INSERT_LINE,
            [
                (line.id, charge.id, position, line.service, line.basis, line.amount.amount_minor)
                for position, line in enumerate(charge.lines)
            ],
        )

    def find(self, charge_id: UUID) -> Charge | None:
        row = self.queries.one(SELECT_CHARGE, charge_id)
        return self._charges([row])[0] if row else None

    def published(self, account_id: UUID, period: date | None) -> list[Charge]:
        return self._charges(self.queries.all(SELECT_PUBLISHED, account_id, period, period))

    def _charges(self, rows: list[Row]) -> list[Charge]:
        if not rows:
            return []
        ids = [row["id"] for row in rows]
        by_charge: dict[UUID, list[ChargeLine]] = {key: [] for key in ids}
        for line in self.queries.all(SELECT_LINES, ids):
            by_charge[line["charge_id"]].append(
                ChargeLine(
                    line["id"],
                    line["service"],
                    line["calculation_basis"],
                    Money(line["amount_minor"]),
                )
            )
        return [
            Charge(
                row["id"],
                row["account_id"],
                BillingPeriod(row["period"].isoformat()[:7]),
                Money(row["amount_minor"]),
                tuple(by_charge[row["id"]]),
                row["created_at"],
                row["published_at"],
            )
            for row in rows
        ]

    def publish(self, charge: Charge) -> None:
        try:
            result = self.queries.one(PUBLISH_CHARGE, charge.published_at, charge.id)
        except UniqueViolation as error:
            if error.diag.constraint_name == "one_published_charge":
                raise PeriodAlreadyPublished(
                    "За этот месяц уже опубликовано начисление."
                ) from error
            raise
        if result is None:
            if self.queries.one(SELECT_CHARGE, charge.id):
                raise AlreadyPublished("Начисление уже опубликовано.")
            raise ChargeNotFound("Ресурс не найден.")
