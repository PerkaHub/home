"""Надёжная передача событий публикации."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE event_outbox (
            id uuid PRIMARY KEY, kind text NOT NULL, payload jsonb NOT NULL,
            request_id text, created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz
        );
        CREATE INDEX event_outbox_pending ON event_outbox (created_at, id)
            WHERE published_at IS NULL;
        CREATE TABLE event_receipts (
            consumer text NOT NULL, event_id uuid NOT NULL,
            handled_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (consumer, event_id)
        );
        CREATE TABLE resident_notifications (
            event_id uuid PRIMARY KEY, kind text NOT NULL, subject_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
    """)


def downgrade() -> None:
    op.execute("DROP TABLE resident_notifications, event_receipts, event_outbox")
