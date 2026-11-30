REPORT_COLUMNS = """
    id, house_id, author_id, to_char(period, 'YYYY-MM') AS period, amount_minor,
    categories, published_at,
    CASE WHEN published_at IS NULL THEN 'draft' ELSE 'published' END AS status
"""
CREATE_REPORT = (
    """
    INSERT INTO expense_reports (id, house_id, author_id, period, amount_minor, categories)
    VALUES (%s, %s, %s, %s, %s, %s) RETURNING
"""
    + REPORT_COLUMNS
)
PUBLISH_REPORT = (
    """
    UPDATE expense_reports SET published_at = now() WHERE id = %s AND published_at IS NULL RETURNING
"""
    + REPORT_COLUMNS
)
GET_REPORT = "SELECT " + REPORT_COLUMNS + " FROM expense_reports WHERE id = %s"
LIST_REPORTS = (
    "SELECT "
    + REPORT_COLUMNS
    + """
    FROM expense_reports WHERE house_id = %s AND published_at IS NOT NULL
        AND (%s::date IS NULL OR period = %s)
    ORDER BY period DESC
"""
)
