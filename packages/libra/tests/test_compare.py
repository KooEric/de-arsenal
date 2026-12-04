from pathlib import Path

import pytest
from _warehouse import OLD, build

from arsenal_core.errors import FatalError
from libra.compare import Query, family, is_complex, plain, run
from libra.engines import DuckDBEngine


@pytest.fixture
def engine(tmp_path: Path):
    e = DuckDBEngine(build(tmp_path / "w.duckdb"))
    yield e
    e.close()


def diff(engine: DuckDBEngine, new: str, key: list[str] | None = None, where: str | None = None):
    return run(engine, Query(OLD, where), Query(new, where), key or [], ("old", "new"))


def test_identical_queries_report_no_change(engine: DuckDBEngine) -> None:
    report = diff(engine, OLD, ["order_id"])
    assert report.metrics()["rows_delta"] == 0
    assert report.keys == {"only_before": 0, "only_after": 0, "in_both": 100}
    assert report.changes is not None and report.changes["changed_rows"] == 0
    assert report.schema == {"added": [], "removed": [], "retyped": []}


def test_join_fan_out_shows_duplicate_keys(engine: DuckDBEngine) -> None:
    new = (
        "SELECT o.order_id, o.customer_id, o.amount, o.status FROM orders o "
        "JOIN (SELECT order_id FROM orders UNION ALL SELECT order_id FROM extra) x "
        "USING (order_id)"
    )
    report = diff(engine, new, ["order_id"])
    assert report.after.rows == 105
    assert report.after.duplicate_keys == 5
    assert report.before.duplicate_keys == 0
    assert report.changes is not None and report.changes["compared_keys"] == 95


def test_changed_values_are_counted_per_column(engine: DuckDBEngine) -> None:
    new = (
        "SELECT order_id, customer_id, "
        "CASE WHEN order_id <= 10 THEN amount + 1 ELSE amount END AS amount, status FROM orders"
    )
    report = diff(engine, new, ["order_id"])
    assert report.changes is not None
    assert report.changes["columns"] == {"customer_id": 0, "amount": 10, "status": 0}
    assert report.changes["changed_rows"] == 10
    assert report.before.columns["amount"]["sum"] == 50500
    assert report.after.columns["amount"]["sum"] == 50510


def test_filtered_rows_show_as_keys_only_before(engine: DuckDBEngine) -> None:
    report = diff(engine, OLD + " WHERE order_id > 20", ["order_id"])
    assert report.keys == {"only_before": 20, "only_after": 0, "in_both": 80}


def test_schema_changes_and_incompatible_types(engine: DuckDBEngine) -> None:
    new = (
        "SELECT order_id, CAST(customer_id AS VARCHAR) AS customer_id, amount, 1 AS flag "
        "FROM orders"
    )
    report = diff(engine, new, ["order_id"])
    assert [c["name"] for c in report.schema["added"]] == ["flag"]
    assert [c["name"] for c in report.schema["removed"]] == ["status"]
    assert [c["name"] for c in report.schema["retyped"]] == ["customer_id"]
    assert report.changes is not None and report.changes["not_compared"] == ["customer_id"]


def test_string_values_never_return(engine: DuckDBEngine) -> None:
    status = diff(engine, OLD).after.columns["status"]
    assert set(status) == {"type", "nulls", "distinct_approx"}


def test_composite_key_and_null_keys(engine: DuckDBEngine) -> None:
    new = (
        "SELECT CASE WHEN order_id = 1 THEN NULL ELSE order_id END AS order_id, "
        "customer_id, amount, status FROM orders"
    )
    report = diff(engine, new, ["order_id", "customer_id"])
    assert report.after.null_keys == 1
    assert report.keys == {"only_before": 1, "only_after": 0, "in_both": 99}


def test_without_key_only_profiles_compare(engine: DuckDBEngine) -> None:
    report = diff(engine, OLD + " LIMIT 50")
    assert report.keys is None and report.changes is None
    assert "only_before" not in report.metrics()


def test_where_limits_both_sides(engine: DuckDBEngine) -> None:
    report = diff(engine, OLD, ["order_id"], where="order_id <= 10")
    assert report.before.rows == report.after.rows == 10


def test_missing_key_column_is_refused(engine: DuckDBEngine) -> None:
    with pytest.raises(FatalError, match="key column nope"):
        diff(engine, OLD, ["nope"])


def test_type_helpers() -> None:
    assert family("DECIMAL(22,1)") == family("BIGINT") == "numeric"
    assert family("VARCHAR(10)") == family("string") == "string"
    assert family("DATE") == "date"
    assert is_complex("STRUCT(a INTEGER)") and is_complex("INTEGER[]")
    assert plain(__import__("decimal").Decimal("2.0")) == 2
    assert plain(__import__("decimal").Decimal("2.5")) == 2.5


def test_key_matches_case_insensitively(engine: DuckDBEngine) -> None:
    upper = "SELECT order_id AS ORDER_ID, amount FROM orders"
    report = run(engine, Query(upper), Query(upper), ["order_id"], ("a", "b"))
    assert report.key == ["ORDER_ID"]
    assert report.keys == {"only_before": 0, "only_after": 0, "in_both": 100}


def test_nested_and_non_finite_columns_do_not_break_the_diff() -> None:
    """A list or struct of integers is not summed, and a NaN total stays valid JSON."""
    import json

    from libra.report import to_json

    engine = DuckDBEngine()
    try:
        sql = (
            "SELECT 1 AS id, [1, 2] AS tags, {'a': 1} AS detail, "
            "'nan'::DOUBLE AS ratio, now() AS seen_at, true AS ok"
        )
        report = run(engine, Query(sql), Query(sql), ["id"], ("old", "new"))
    finally:
        engine.close()
    assert "sum" not in report.after.columns["tags"]
    assert "sum" not in report.after.columns["detail"]
    assert report.after.columns["ratio"]["sum"] == "nan"
    assert report.changes is not None and report.changes["not_compared"] == []
    assert json.loads(to_json(report, []))["after"]["columns"]["ratio"]["sum"] == "nan"


@pytest.mark.parametrize(
    ("type_name", "expected"),
    [
        ("TIMESTAMP WITH TIME ZONE", "timestamp"),
        ("TIMESTAMP_NTZ", "timestamp"),
        ("TIMESTAMP_LTZ", "timestamp"),
        ("timestamp", "timestamp"),
        ("DATETIME", "timestamp"),
        ("BOOLEAN", "boolean"),
        ("bool", "boolean"),
        ("DATE", "date"),
        ("INTEGER[]", "integer[]"),
        ("STRUCT(a INTEGER)", "struct"),
        ("DECIMAL(18,3)", "numeric"),
    ],
)
def test_family_names_match_the_contract_vocabulary(type_name: str, expected: str) -> None:
    assert family(type_name) == expected
