"""Схема доступа, начислений, расходов и оплаты."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE organizations (
            id uuid PRIMARY KEY,
            name text NOT NULL CHECK (btrim(name) <> '')
        );
        CREATE TABLE users (
            id uuid PRIMARY KEY,
            email text NOT NULL UNIQUE CHECK (email = lower(email) AND btrim(email) <> ''),
            password_hash text NOT NULL CHECK (split_part(password_hash, '$', 2) = 'argon2id'),
            role text NOT NULL CHECK (role IN ('resident', 'representative', 'accountant')),
            organization_id uuid REFERENCES organizations(id) ON DELETE RESTRICT,
            CHECK ((role = 'resident') = (organization_id IS NULL))
        );
        CREATE TABLE houses (
            id uuid PRIMARY KEY,
            organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
            address text NOT NULL CHECK (btrim(address) <> ''),
            UNIQUE (organization_id, address)
        );
        CREATE TABLE accounts (
            id uuid PRIMARY KEY,
            house_id uuid NOT NULL REFERENCES houses(id) ON DELETE RESTRICT,
            number text NOT NULL CHECK (btrim(number) <> ''),
            UNIQUE (house_id, number)
        );
        CREATE TABLE invitations (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            code_hash char(64) NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            used_at timestamptz
        );
        CREATE TABLE memberships (
            user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
            account_id uuid NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE RESTRICT,
            invitation_id uuid NOT NULL UNIQUE REFERENCES invitations(id) ON DELETE RESTRICT
        );
        CREATE TABLE refresh_sessions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL,
            consumed_at timestamptz
        );
        CREATE TABLE charges (
            id uuid PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            period date NOT NULL CHECK (extract(day FROM period) = 1),
            amount_minor bigint NOT NULL CHECK (amount_minor BETWEEN 1 AND 100000000),
            created_at timestamptz NOT NULL,
            published_at timestamptz,
            CHECK (published_at IS NULL OR published_at >= created_at)
        );
        CREATE UNIQUE INDEX one_published_charge
            ON charges (account_id, period) WHERE published_at IS NOT NULL;
        CREATE TABLE charge_lines (
            id uuid PRIMARY KEY,
            charge_id uuid NOT NULL REFERENCES charges(id) ON DELETE RESTRICT,
            position integer NOT NULL CHECK (position >= 0),
            service text NOT NULL CHECK (btrim(service) <> ''),
            basis text NOT NULL CHECK (btrim(basis) <> ''),
            amount_minor bigint NOT NULL CHECK (amount_minor > 0),
            UNIQUE (charge_id, position)
        );
        CREATE FUNCTION protect_published_charge() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.published_at IS NOT NULL THEN
                RAISE EXCEPTION 'published charge is immutable' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER immutable_charge BEFORE UPDATE OR DELETE ON charges
            FOR EACH ROW EXECUTE FUNCTION protect_published_charge();

        CREATE TABLE expense_reports (
            id uuid PRIMARY KEY,
            house_id uuid NOT NULL REFERENCES houses(id) ON DELETE RESTRICT,
            author_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            period date NOT NULL CHECK (extract(day FROM period) = 1),
            amount_minor bigint NOT NULL CHECK (amount_minor >= 0),
            categories jsonb NOT NULL CHECK (jsonb_typeof(categories) = 'array'),
            published_at timestamptz
        );
        CREATE UNIQUE INDEX one_published_report
            ON expense_reports (house_id, period) WHERE published_at IS NOT NULL;
        CREATE TABLE payment_quotes (
            id uuid PRIMARY KEY,
            charge_id uuid NOT NULL REFERENCES charges(id) ON DELETE RESTRICT,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            amount_minor bigint NOT NULL CHECK (amount_minor > 0),
            fee_minor bigint NOT NULL CHECK (fee_minor >= 0),
            recipient text NOT NULL CHECK (btrim(recipient) <> ''),
            expires_at timestamptz NOT NULL
        );
        CREATE TABLE payment_attempts (
            id uuid PRIMARY KEY,
            quote_id uuid NOT NULL REFERENCES payment_quotes(id) ON DELETE RESTRICT,
            charge_id uuid NOT NULL REFERENCES charges(id) ON DELETE RESTRICT,
            account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
            idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 128),
            status text NOT NULL CHECK (status IN ('created', 'pending', 'succeeded', 'rejected')),
            created_at timestamptz NOT NULL DEFAULT now(),
            replay_until timestamptz NOT NULL,
            reconciliation_required boolean NOT NULL DEFAULT false,
            payment_url text,
            UNIQUE (user_id, idempotency_key)
        );
        CREATE UNIQUE INDEX one_active_or_paid_attempt
            ON payment_attempts (charge_id) WHERE status IN ('created','pending','succeeded');
        CREATE TABLE provider_events (
            id text PRIMARY KEY,
            attempt_id uuid NOT NULL REFERENCES payment_attempts(id) ON DELETE RESTRICT,
            payload_hash char(64) NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now()
        );
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE provider_events, payment_attempts, payment_quotes, expense_reports,
            charge_lines, charges, refresh_sessions, memberships, invitations,
            accounts, houses, users, organizations;
        DROP FUNCTION protect_published_charge();
    """)
