"""Индексы чтения начислений и истории."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Последняя страница попыток жителя и переход по курсору.
        CREATE INDEX payment_history ON payment_attempts
            (user_id, account_id, created_at DESC, id DESC);
        -- Сверка только незавершённых попыток.
        CREATE INDEX payment_reconciliation ON payment_attempts (created_at, id)
            WHERE status IN ('created', 'pending');
    """)


def downgrade() -> None:
    op.execute("DROP INDEX payment_reconciliation, payment_history")
