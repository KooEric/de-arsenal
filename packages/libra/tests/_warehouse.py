"""A small DuckDB warehouse shared by the tests."""

from __future__ import annotations

from pathlib import Path

import duckdb

OLD = "SELECT order_id, customer_id, amount, status FROM orders"


def build(path: Path) -> str:
    db = duckdb.connect(str(path))
    db.execute(
        "CREATE OR REPLACE TABLE orders AS SELECT i AS order_id, i % 7 AS customer_id, "
        "CAST(i * 10 AS DECIMAL(12, 2)) AS amount, "
        "CASE WHEN i % 3 = 0 THEN 'paid' ELSE 'open' END AS status FROM range(1, 101) t(i)"
    )
    db.execute("CREATE OR REPLACE TABLE extra AS SELECT i AS order_id FROM range(1, 6) t(i)")
    db.close()
    return str(path)
