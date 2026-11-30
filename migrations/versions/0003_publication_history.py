"""Таблица истории публикаций начисления."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE charge_publications (
            charge_id uuid PRIMARY KEY REFERENCES charges(id) ON DELETE RESTRICT,
            published_at timestamptz NOT NULL
        );
        INSERT INTO charge_publications SELECT id, published_at
            FROM charges WHERE published_at IS NOT NULL;
        CREATE FUNCTION record_publication() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO charge_publications VALUES (NEW.id, NEW.published_at);
            RETURN NEW;
        END $$;
        CREATE TRIGGER record_charge_publication AFTER UPDATE OF published_at ON charges
            FOR EACH ROW WHEN (OLD.published_at IS NULL AND NEW.published_at IS NOT NULL)
            EXECUTE FUNCTION record_publication();
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER record_charge_publication ON charges;
        DROP FUNCTION record_publication();
        DROP TABLE charge_publications;
    """)
