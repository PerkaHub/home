"""Сжатие схемы после перехода к расчётному основанию."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DROP TRIGGER sync_charge_basis ON charge_lines;
        ALTER TABLE charge_lines DROP COLUMN basis;
    """)


def downgrade() -> None:
    # Старое поле восстанавливается по актуальному значению, без истории изменений.
    op.execute("""
        ALTER TABLE charge_lines ADD COLUMN basis text;
        UPDATE charge_lines SET basis = calculation_basis;
        ALTER TABLE charge_lines ALTER COLUMN basis SET NOT NULL;
        ALTER TABLE charge_lines ADD CHECK (btrim(basis) <> '');
        CREATE TRIGGER sync_charge_basis BEFORE INSERT OR UPDATE ON charge_lines
            FOR EACH ROW EXECUTE FUNCTION sync_charge_basis();
    """)
