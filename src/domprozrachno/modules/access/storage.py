from uuid import UUID

from ...database import Queries, Row
from .authorization import Actor

ACCOUNT_ACCESS = """
    SELECT a.id FROM accounts a JOIN houses h ON h.id = a.house_id
    WHERE a.id = %s AND (
        h.organization_id = %s OR EXISTS (
            SELECT 1 FROM memberships m WHERE m.account_id = a.id AND m.user_id = %s
        )
    )
"""
HOUSE_ACCESS = """
    SELECT h.id FROM houses h WHERE h.id = %s AND (
        h.organization_id = %s OR EXISTS (
            SELECT 1 FROM accounts a JOIN memberships m ON m.account_id = a.id
            WHERE a.house_id = h.id AND m.user_id = %s
        )
    )
"""
CURRENT_ACCOUNT = """
    SELECT a.id, a.house_id, a.number FROM accounts a
    JOIN memberships m ON a.id = m.account_id WHERE m.user_id = %s
"""
CREATE_HOUSE = """
    INSERT INTO houses (id, organization_id, address) VALUES (%s, %s, %s)
    RETURNING id, address
"""
CREATE_ACCOUNT = """
    INSERT INTO accounts (id, house_id, number) VALUES (%s, %s, %s)
    RETURNING id, house_id, number
"""
CREATE_INVITATION = """
    INSERT INTO invitations (id, account_id, code_hash, expires_at)
    VALUES (%s, %s, %s, now() + interval '24 hours') RETURNING id, expires_at
"""
INVITATION_ACCOUNT = """
    SELECT i.id, i.used_at, i.expires_at > now() AS active, i.account_id, a.house_id
    FROM invitations i JOIN accounts a ON a.id = i.account_id
    WHERE i.code_hash = %s FOR UPDATE OF i
"""
ACCEPT_INVITATION = """
    INSERT INTO memberships (user_id, account_id, invitation_id) VALUES (%s, %s, %s)
    ON CONFLICT DO NOTHING RETURNING account_id
"""
MARK_USED = "UPDATE invitations SET used_at = now() WHERE id = %s"
USER_BY_EMAIL = "SELECT id, role, organization_id, password_hash FROM users WHERE email = %s"
USER_BY_ID = "SELECT id, role, organization_id FROM users WHERE id = %s"
ISSUE_REFRESH = "INSERT INTO refresh_sessions (id, user_id, expires_at) VALUES (%s, %s, %s)"
ROTATE_REFRESH = """
    UPDATE refresh_sessions SET consumed_at = now()
    WHERE id = %s AND user_id = %s AND consumed_at IS NULL AND expires_at > now()
    RETURNING id
"""
REVOKE_REFRESH = """
    UPDATE refresh_sessions SET consumed_at = now() WHERE id = %s AND consumed_at IS NULL
"""


class AccessRepository:
    def __init__(self, queries: Queries, actor: Actor) -> None:
        self.queries = queries
        self.actor = actor

    def allows_account(self, account_id: UUID) -> bool:
        return (
            self.queries.one(
                ACCOUNT_ACCESS, account_id, self.actor.organization_id, self.actor.user_id
            )
            is not None
        )

    def allows_house(self, house_id: UUID) -> bool:
        return (
            self.queries.one(HOUSE_ACCESS, house_id, self.actor.organization_id, self.actor.user_id)
            is not None
        )

    def current_account(self) -> Row | None:
        return self.queries.one(CURRENT_ACCOUNT, self.actor.user_id)
