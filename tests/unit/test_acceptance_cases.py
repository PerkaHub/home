from datetime import UTC, datetime
from uuid import UUID

import pytest

from domprozrachno.api.failures import APIError
from domprozrachno.api.security import require_role
from domprozrachno.modules.access.authorization import Actor, Role
from domprozrachno.modules.billing.domain.errors import AlreadyPublished, InvalidCharge
from domprozrachno.modules.billing.domain.models import BillingPeriod, Charge, ChargeLine, Money

NOW = datetime(2026, 11, 30, tzinfo=UTC)


def charge(amount: int, line_amounts: tuple[int, ...]) -> Charge:
    return Charge(
        UUID(int=1),
        UUID(int=2),
        BillingPeriod("2026-11"),
        Money(amount),
        tuple(
            ChargeLine(UUID(int=i + 3), "Вода", "Счётчик", Money(cents))
            for i, cents in enumerate(line_amounts)
        ),
        NOW,
    )


@pytest.mark.parametrize(
    ("total", "accepted"),
    [
        (0, False),
        (1, True),
        (2, True),
        (99_999_999, True),
        (100_000_000, True),
        (100_000_001, False),
    ],
)
def test_ac02_3_sum_boundaries(total: int, accepted: bool) -> None:
    if accepted:
        assert charge(total, (total,)).amount.amount_minor == total
    else:
        with pytest.raises(InvalidCharge):
            charge(total, (total,))


@pytest.mark.parametrize(
    ("period", "accepted"),
    [
        ("2026-01", True),
        ("2026-12", True),
        ("2026-00", False),
        ("2026-13", False),
        ("0000-01", False),
        ("2026-1", False),
        ("2026-12-01", False),
    ],
)
def test_ac02_4_period_equivalence_classes(period: str, accepted: bool) -> None:
    if accepted:
        assert BillingPeriod(period).value == period
    else:
        with pytest.raises(InvalidCharge):
            BillingPeriod(period)


@pytest.mark.parametrize(
    ("total", "lines", "accepted"),
    [
        (30, (10, 20), True),
        (1, (1,), True),
        (2, (), False),
        (2, (1,), False),
        (2, (0, 2), False),
        (2, (-1, 3), False),
        (2, (True, 1), False),
    ],
)
def test_ac02_1_and_4_charge_decision_table(
    total: int,
    lines: tuple[int, ...],
    accepted: bool,
) -> None:
    if accepted:
        assert charge(total, lines).amount.amount_minor == total
    else:
        with pytest.raises(InvalidCharge):
            charge(total, lines)


def test_ac02_2_published_is_terminal() -> None:
    draft = charge(1, (1,))
    assert draft.status == "draft"
    published = draft.publish(NOW)
    assert (published.status, published.published_at) == ("published", NOW)
    with pytest.raises(AlreadyPublished):
        published.publish(NOW)
    assert draft.status == "draft"


@pytest.mark.parametrize(
    ("role", "action", "accepted"),
    [
        ("resident", "chargesRead", True),
        ("resident", "chargesPublish", False),
        ("resident", "reportsPublish", False),
        ("accountant", "chargesRead", True),
        ("accountant", "chargesPublish", True),
        ("accountant", "reportsPublish", False),
        ("representative", "chargesRead", False),
        ("representative", "chargesPublish", False),
        ("representative", "reportsPublish", True),
    ],
)
def test_fr01_role_operation_pairs(role: Role, action: str, accepted: bool) -> None:
    rules: dict[str, tuple[Role, ...]] = {
        "chargesRead": ("resident", "accountant"),
        "chargesPublish": ("accountant",),
        "reportsPublish": ("representative",),
    }
    actor = Actor(UUID(int=1), role, None if role == "resident" else UUID(int=2), UUID(int=3))
    if accepted:
        require_role(actor, *rules[action])
    else:
        with pytest.raises(APIError) as error:
            require_role(actor, *rules[action])
        assert error.value.status == 403
