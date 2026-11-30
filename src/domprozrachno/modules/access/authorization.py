from dataclasses import dataclass
from typing import Literal
from uuid import UUID

type Role = Literal["representative", "accountant", "resident"]


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    role: Role
    organization_id: UUID | None
    session_id: UUID
