"""Транзакционный журнал значимых действий."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE audit_log (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at timestamptz NOT NULL DEFAULT now(),
            action text NOT NULL CHECK (btrim(action) <> ''),
            subject_id uuid NOT NULL,
            actor_id uuid,
            request_id text NOT NULL CHECK (length(request_id) BETWEEN 1 AND 64)
        );
        CREATE FUNCTION reject_audit_edit() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit is append-only' USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
            FOR EACH STATEMENT EXECUTE FUNCTION reject_audit_edit();
    """)


def downgrade() -> None:
    op.execute("DROP TABLE audit_log; DROP FUNCTION reject_audit_edit();")
