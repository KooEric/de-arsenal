"""arsenal_core.security — column sensitivity classification and sensitivity.yaml overrides."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from arsenal_core.errors import FatalError
from arsenal_core.security import (
    ColumnProfile,
    Overrides,
    Sensitivity,
    classify,
    load_overrides,
)


def col(
    name: str,
    dtype: str = "VARCHAR",
    samples: tuple[object, ...] = (),
    distinct: int | None = None,
    rows: int = 1000,
) -> ColumnProfile:
    return ColumnProfile(
        name=name, dtype=dtype, samples=samples, distinct_count=distinct, row_count=rows
    )


def test_override_wins() -> None:
    assert classify(col("email"), override=Sensitivity.PLAIN) is Sensitivity.PLAIN


@pytest.mark.parametrize("name", ["email", "user_email", "customerPhone", "card_no", "jumin"])
def test_sensitive_names(name: str) -> None:
    assert classify(col(name)) is Sensitivity.SENSITIVE


def test_pii_values_beat_categorical() -> None:
    assert classify(col("status", samples=("kim@example.com",), distinct=3)) is (
        Sensitivity.SENSITIVE
    )


def test_low_cardinality_string_is_categorical() -> None:
    assert classify(col("status", samples=("paid", "cancelled"), distinct=2)) is (
        Sensitivity.CATEGORICAL
    )


def test_high_cardinality_string_is_free_text() -> None:
    assert classify(col("memo", samples=("hi",), distinct=900)) is Sensitivity.FREE_TEXT


def test_unknown_distinct_count_is_free_text() -> None:
    assert classify(col("memo", samples=("hi",), distinct=None)) is Sensitivity.FREE_TEXT


def test_numeric_is_plain() -> None:
    assert classify(col("amount", dtype="DOUBLE", samples=(1.5, None))) is Sensitivity.PLAIN


def test_dataset_pii_promotes_free_text() -> None:
    assert classify(col("memo", distinct=900), dataset_pii=True) is Sensitivity.SENSITIVE


def test_non_string_samples_do_not_raise() -> None:
    classify(col("status", samples=(1, None, b"x"), distinct=3))


def test_overrides_most_specific_wins(tmp_path: Path) -> None:
    (tmp_path / "sensitivity.yaml").write_text(
        "columns:\n  '*.memo': sensitive\n  orders.memo: plain\n"
    )
    o = load_overrides(tmp_path)
    assert o.lookup("orders", "memo") is Sensitivity.PLAIN
    assert o.lookup("users", "memo") is Sensitivity.SENSITIVE
    assert o.lookup("users", "id") is None


def test_missing_override_file_is_empty(tmp_path: Path) -> None:
    assert load_overrides(tmp_path).digest() == ""


def test_invalid_override_label_raises(tmp_path: Path) -> None:
    (tmp_path / "sensitivity.yaml").write_text("columns:\n  '*.memo': secret\n")
    with pytest.raises(FatalError, match="sensitivity.yaml"):
        load_overrides(tmp_path)


# --- builder's-call coverage -------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "userName",
        "full_name",
        "customer-name",
        "first.name",
        "username",
        "LastName",
        "SSNNumber",
        "ssn2",
        "account_id",
        "account_no",
        "card_number",
        "api_token",
        "passwd",
        "birth_date",
        "date_of_birth",
        "dob",
        "home_address",
        "mobile_no",
        "고객이름",
        "전화번호",
    ],
)
def test_more_sensitive_names(name: str) -> None:
    assert classify(col(name, distinct=2)) is Sensitivity.SENSITIVE


@pytest.mark.parametrize(
    "name",
    [
        "name",
        "table_name",
        "file_name",
        "event_name",
        "product_name",
        "card_type",
        "account_type",
        "account_status",
        "token_count",
        "tokens",
        "cardinal",
        "accountant",
        "status",
    ],
)
def test_non_sensitive_names(name: str) -> None:
    assert classify(col(name, distinct=2)) is Sensitivity.CATEGORICAL


def test_qualifier_does_not_hide_pii_values() -> None:
    profile = col("card_type", samples=("4111 1111 1111 1111",), distinct=2)
    assert classify(profile) is Sensitivity.SENSITIVE


@pytest.mark.parametrize("dtype", ["VARCHAR", "text", "STRING", "CHAR(3)", "Utf8String"])
def test_string_dtypes(dtype: str) -> None:
    assert classify(col("memo", dtype=dtype, distinct=900)) is Sensitivity.FREE_TEXT


@pytest.mark.parametrize("dtype", ["BIGINT", "DATE", "TIMESTAMP", "BOOLEAN", "DECIMAL(10,2)"])
def test_non_string_dtypes_are_plain(dtype: str) -> None:
    assert classify(col("memo", dtype=dtype, distinct=900)) is Sensitivity.PLAIN


def test_dataset_pii_leaves_categorical_and_plain() -> None:
    assert classify(col("status", distinct=2), dataset_pii=True) is Sensitivity.CATEGORICAL
    assert classify(col("n", dtype="INT"), dataset_pii=True) is Sensitivity.PLAIN


def test_override_is_not_promoted_by_dataset_pii() -> None:
    profile = col("memo", distinct=900)
    assert classify(profile, override=Sensitivity.FREE_TEXT, dataset_pii=True) is (
        Sensitivity.FREE_TEXT
    )


def test_categorical_needs_low_ratio_and_known_rows() -> None:
    assert classify(col("status", distinct=50, rows=1000)) is Sensitivity.CATEGORICAL
    assert classify(col("status", distinct=51, rows=1000)) is Sensitivity.FREE_TEXT
    assert classify(col("status", distinct=30, rows=100)) is Sensitivity.FREE_TEXT
    assert classify(col("status", distinct=0, rows=0)) is Sensitivity.FREE_TEXT


class _Unprintable:
    def __str__(self) -> str:
        raise RuntimeError("boom")


def test_odd_samples_do_not_raise_and_are_scanned() -> None:
    samples: tuple[object, ...] = (
        datetime(2026, 1, 1),
        b"\xff\xfe",
        memoryview(b"kim"),
        _Unprintable(),
        {"contact": "kim@example.com"},
    )
    assert classify(col("status", samples=samples, distinct=3)) is Sensitivity.SENSITIVE
    assert classify(col("status", samples=(b"kim@example.com",), distinct=3)) is (
        Sensitivity.SENSITIVE
    )


def test_column_profile_is_frozen() -> None:
    profile = col("status")
    with pytest.raises(ValueError):
        profile.name = "other"  # type: ignore[misc]


# --- overrides ---------------------------------------------------------------------------


def _write(tmp_path: Path, text: str) -> Path:
    (tmp_path / "sensitivity.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_pattern_beats_star_and_exact_beats_pattern(tmp_path: Path) -> None:
    o = load_overrides(
        _write(
            tmp_path,
            "columns:\n  '*.memo': sensitive\n  'ord*.memo': free_text\n  'orders.memo': plain\n",
        )
    )
    assert o.lookup("orders", "memo") is Sensitivity.PLAIN
    assert o.lookup("ordinals", "memo") is Sensitivity.FREE_TEXT
    assert o.lookup("users", "memo") is Sensitivity.SENSITIVE


def test_longer_pattern_wins_and_dataset_may_contain_dots(tmp_path: Path) -> None:
    o = load_overrides(
        _write(
            tmp_path,
            "columns:\n  'db.*.memo': plain\n  'db.sales_*.memo': sensitive\n",
        )
    )
    assert o.lookup("db.sales_2026", "memo") is Sensitivity.SENSITIVE
    assert o.lookup("db.users", "memo") is Sensitivity.PLAIN


def test_lookup_is_case_insensitive(tmp_path: Path) -> None:
    o = load_overrides(_write(tmp_path, "columns:\n  Orders.Memo: sensitive\n"))
    assert o.lookup("orders", "MEMO") is Sensitivity.SENSITIVE


def test_items_and_digest(tmp_path: Path) -> None:
    a = load_overrides(_write(tmp_path, "columns:\n  b.x: plain\n  '*.y': sensitive\n"))
    assert a.items() == (("*.y", Sensitivity.SENSITIVE), ("b.x", Sensitivity.PLAIN))
    reordered = load_overrides(_write(tmp_path, "columns:\n  '*.y': sensitive\n  b.x: plain\n"))
    assert len(a.digest()) == 64
    assert a.digest() == reordered.digest()
    changed = load_overrides(_write(tmp_path, "columns:\n  '*.y': plain\n  b.x: plain\n"))
    assert changed.digest() != a.digest()


def test_empty_overrides() -> None:
    empty = Overrides.empty()
    assert empty.items() == ()
    assert empty.digest() == ""
    assert empty.lookup("a", "b") is None


@pytest.mark.parametrize("text", ["", "columns:\n", "columns: {}\n"])
def test_empty_file_is_empty(tmp_path: Path, text: str) -> None:
    assert load_overrides(_write(tmp_path, text)).items() == ()


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("columns: [a\n", "invalid YAML"),
        ("- a\n- b\n", "mapping"),
        ("columns:\n  - orders.memo\n", "'columns' must be a mapping"),
        ("column:\n  orders.memo: plain\n", "unknown top-level key"),
        ("columns:\n  memo: plain\n", "'memo'"),
        ("columns:\n  '.memo': plain\n", "'.memo'"),
        ("columns:\n  'orders.': plain\n", "'orders.'"),
        ("columns:\n  1: plain\n", "keys must be strings"),
        ("columns:\n  orders.memo: 3\n", "'orders.memo'"),
        ("columns:\n  orders.memo: plain\n  ORDERS.memo: sensitive\n", "conflicting"),
    ],
)
def test_malformed_files_raise(tmp_path: Path, text: str, detail: str) -> None:
    with pytest.raises(FatalError, match="sensitivity.yaml") as excinfo:
        load_overrides(_write(tmp_path, text))
    assert detail in str(excinfo.value)


def test_error_does_not_echo_unrelated_values(tmp_path: Path) -> None:
    text = "columns:\n  orders.memo: plain\n  users.notes: kim@example.com\n"
    with pytest.raises(FatalError) as excinfo:
        load_overrides(_write(tmp_path, text))
    message = str(excinfo.value)
    assert "users.notes" in message
    assert "orders.memo" not in message
    assert "kim@example.com" not in message


def test_unreadable_file_raises(tmp_path: Path) -> None:
    (tmp_path / "sensitivity.yaml").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(FatalError, match="sensitivity.yaml"):
        load_overrides(tmp_path)
