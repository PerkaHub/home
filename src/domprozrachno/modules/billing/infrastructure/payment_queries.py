CHARGE_TO_PAY = """
    SELECT c.account_id, c.amount_minor, o.name AS recipient
    FROM charges c JOIN accounts a ON a.id = c.account_id
    JOIN houses h ON h.id = a.house_id JOIN organizations o ON o.id = h.organization_id
    WHERE c.id = %s AND c.published_at IS NOT NULL
"""
ACTIVE_ATTEMPT = """
    SELECT id FROM payment_attempts
    WHERE charge_id = %s AND status IN ('created', 'pending', 'succeeded')
"""
ISSUE_QUOTE = """
    INSERT INTO payment_quotes
        (id, charge_id, user_id, amount_minor, fee_minor, recipient, expires_at)
    VALUES (%s, %s, %s, %s, %s, %s, now() + interval '10 minutes')
    RETURNING id, charge_id, amount_minor, fee_minor, amount_minor + fee_minor AS total_minor,
              recipient, expires_at, 1 AS fee_percent
"""
LOCK_KEY = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"
READ_QUOTE = """
    SELECT q.*, q.expires_at > now() AS active, c.account_id, o.name AS current_recipient
    FROM payment_quotes q JOIN charges c ON c.id = q.charge_id
    JOIN accounts a ON a.id = c.account_id JOIN houses h ON h.id = a.house_id
    JOIN organizations o ON o.id = h.organization_id
    WHERE q.id = %s AND q.user_id = %s FOR UPDATE OF c
"""
CREATE_ATTEMPT = """
    INSERT INTO payment_attempts
        (id, quote_id, charge_id, account_id, user_id, idempotency_key, status, replay_until)
    VALUES (%s, %s, %s, %s, %s, %s, 'created', now() + interval '24 hours')
"""
ATTEMPT_COLUMNS = """
    a.id, a.account_id, a.charge_id, q.amount_minor, q.fee_minor,
    q.amount_minor + q.fee_minor AS total_minor,
    'RUB' AS currency, a.status, a.created_at, a.reconciliation_required, a.payment_url
"""
ATTEMPT_JOIN = " FROM payment_attempts a JOIN payment_quotes q ON q.id = a.quote_id "
FIND_ATTEMPT = "SELECT " + ATTEMPT_COLUMNS + ATTEMPT_JOIN + " WHERE a.id = %s"
KEY_ATTEMPT = (
    "SELECT a.quote_id, "
    + ATTEMPT_COLUMNS
    + ATTEMPT_JOIN
    + """
    WHERE a.user_id = %s AND a.idempotency_key = %s
"""
)
ATTEMPT_PAGE = """
    WHERE a.user_id = %s AND a.account_id = %s
        AND (%s::timestamptz IS NULL OR (a.created_at, a.id) < (%s, %s))
    ORDER BY a.created_at DESC, a.id DESC LIMIT %s
"""
LIST_ATTEMPTS = "SELECT " + ATTEMPT_COLUMNS + ATTEMPT_JOIN + ATTEMPT_PAGE
LIST_ATTEMPTS_WITH_DETAILS = (
    "SELECT "
    + ATTEMPT_COLUMNS
    + ", q.recipient, to_char(c.period, 'YYYY-MM') AS charge_period"
    + ATTEMPT_JOIN
    + " JOIN charges c ON c.id = a.charge_id "
    + ATTEMPT_PAGE
)
OWN_ATTEMPT = FIND_ATTEMPT + " AND a.user_id = %s"
EVENT_ATTEMPT = FIND_ATTEMPT + " FOR UPDATE OF a"
STORE_EVENT = """
    INSERT INTO provider_events (id, attempt_id, payload_hash)
    VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING id
"""
FIND_EVENT = "SELECT payload_hash FROM provider_events WHERE id = %s"
FINISH_ATTEMPT = """
    UPDATE payment_attempts SET status = %s, reconciliation_required = false
    WHERE id = %s AND status IN ('created', 'pending')
"""
SET_PENDING = """
    UPDATE payment_attempts SET status = 'pending', payment_url = %s
    WHERE id = %s AND status = 'created'
"""
RECONCILE = """
    WITH batch AS (
        SELECT id FROM payment_attempts
        WHERE status IN ('created', 'pending') AND replay_until <= now()
            AND NOT reconciliation_required
        ORDER BY created_at, id LIMIT 100 FOR UPDATE SKIP LOCKED
    )
    UPDATE payment_attempts a SET status = 'pending', reconciliation_required = true
    FROM batch WHERE a.id = batch.id RETURNING a.id
"""
