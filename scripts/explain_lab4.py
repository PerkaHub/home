import json

import psycopg

from domprozrachno.config import get_settings

CREATE_ROWS = """
    CREATE TEMP TABLE history_plan AS
    SELECT n AS id, n % 20 AS user_id, n % 7 AS account_id,
        now() - n * interval '1 second' AS created_at
    FROM generate_series(1, 15000) n
"""
HISTORY_PLAN = """
    EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
    SELECT id, created_at FROM history_plan
    WHERE user_id = 5 AND account_id = 3
    ORDER BY created_at DESC, id DESC LIMIT 20
"""
CREATE_INDEX = """
    CREATE INDEX history_plan_idx ON history_plan
        (user_id, account_id, created_at DESC, id DESC)
"""


def main() -> None:
    with psycopg.connect(str(get_settings().database_url)) as db:
        db.execute(CREATE_ROWS)
        db.execute("ANALYZE history_plan")
        for label in ("до", "после"):
            if label == "после":
                db.execute(CREATE_INDEX)
            row = db.execute(HISTORY_PLAN).fetchone()
            assert row is not None
            result = row[0][0]
            print(json.dumps({"этап": label, "план": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
