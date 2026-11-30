"""Расширение схемы строки начисления для расчётного основания."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE charge_lines ADD COLUMN calculation_basis text;
        UPDATE charge_lines SET calculation_basis = basis;
        ALTER TABLE charge_lines ALTER COLUMN calculation_basis SET NOT NULL;
        ALTER TABLE charge_lines ADD CHECK (btrim(calculation_basis) <> '');
        CREATE FUNCTION sync_charge_basis() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                NEW.calculation_basis := coalesce(NEW.calculation_basis, NEW.basis);
                NEW.basis := coalesce(NEW.basis, NEW.calculation_basis);
            ELSIF NEW.basis IS DISTINCT FROM OLD.basis THEN
                NEW.calculation_basis := NEW.basis;
            ELSE
                NEW.basis := NEW.calculation_basis;
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER sync_charge_basis BEFORE INSERT OR UPDATE ON charge_lines
            FOR EACH ROW EXECUTE FUNCTION sync_charge_basis();
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER sync_charge_basis ON charge_lines;
        DROP FUNCTION sync_charge_basis();
        ALTER TABLE charge_lines DROP COLUMN calculation_basis;
    """)
