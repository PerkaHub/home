from uuid import UUID

import structlog

from .database import Queries

APPEND_AUDIT = """
    INSERT INTO audit_log (action, subject_id, actor_id, request_id)
    VALUES (%s, %s, %s, %s)
"""


def record(db: Queries, action: str, subject: UUID, actor: UUID | None = None) -> None:
    request_id = structlog.contextvars.get_contextvars().get("request_id", "internal")
    db.execute(APPEND_AUDIT, action, subject, actor, request_id)
