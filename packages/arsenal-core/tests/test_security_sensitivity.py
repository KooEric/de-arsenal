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
    min_count: int | None = None,
) -> ColumnProfile:
    return ColumnProfile(
        name=name,
        dtype=dtype,
        samples=samples,
        distinct_count=distinct,
        row_count=rows,
        min_value_count=min_count,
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
        # bare name and locale-suffixed name
        "name",
        "NAME",
        "name_kr",
        "name_en",
        "name_ko",
        "nameEn",
        # nm after a person prefix
        "cust_nm",
        "customer_nm",
        "full_nm",
        "customerNm",
        "cust_name",
        # concatenated stems
        "useremail",
        "contactphone",
        "userpassword",
        "jumin_no",
        "homeaddress",
        "birthday",
        "passportno",
        "credentialsjson",
        "customername",
        "membername",
        "cardnumber",
        "creditcard",
        "apikey",
        "myapikey",
        # plurals
        "emails",
        "phones",
        "addresses",
        "cards",
        "tokens",
        "accounts",
        # abbreviations
        "addr",
        "home_addr",
        "hp",
        "hp_no",
        "mail",
        "e_mail",
        "eMail",
        "acct_no",
        "cvv",
        "pw",
        "api_key",
        "access_key",
        "secret_key",
        "private_key",
        "cc_num",
        "cc_number",
        "resident_no",
        "social_security",
        "social_security_no",
        # Korean
        "고객명",
        "성함",
        "핸드폰",
        "메일주소",
        "생일",
    ],
)
def test_more_sensitive_names(name: str) -> None:
    assert classify(col(name, distinct=2)) is Sensitivity.SENSITIVE


@pytest.mark.parametrize(
    "name",
    [
        "table_name",
        "file_name",
        "event_name",
        "product_name",
        "productNm",
        "name_type",
        "card_type",
        "account_type",
        "account_status",
        "token_count",
        "email_count",
        "emails_count",
        "address_type",
        "cardinal",
        "accountant",
        "status",
        "primary_key",
        "sort_key",
        "keys",
        "cc_type",
        "security_level",
    ],
)
def test_non_sensitive_names(name: str) -> None:
    assert classify(col(name, distinct=2)) is Sensitivity.CATEGORICAL


def test_qualifier_does_not_hide_pii_values() -> None:
    profile = col("card_type", samples=("4111 1111 1111 1111",), distinct=2)
    assert classify(profile) is Sensitivity.SENSITIVE


@pytest.mark.parametrize(
    "dtype",
    [
        "VARCHAR",
        "text",
        "STRING",
        "CHAR(3)",
        "Utf8String",
        "ENUM('a', 'b')",
        "JSON",
        "BLOB",
        "STRUCT(a INTEGER, b VARCHAR)",
        "INTEGER[]",
        "VARCHAR[]",
        "LIST",
        "MAP(VARCHAR, VARCHAR)",
        "object",
        "SOMETHING_NEW",
        "",
    ],
)
def test_non_allow_listed_dtypes_take_the_string_path(dtype: str) -> None:
    assert classify(col("memo", dtype=dtype, distinct=900)) is Sensitivity.FREE_TEXT
    assert classify(col("memo", dtype=dtype, distinct=2)) is Sensitivity.CATEGORICAL


@pytest.mark.parametrize(
    "dtype",
    [
        "BIGINT",
        "INTEGER",
        "int",
        "SMALLINT",
        "TINYINT",
        "HUGEINT",
        "UBIGINT",
        "UINTEGER",
        "USMALLINT",
        "UTINYINT",
        "UHUGEINT",
        "int64",
        "uint8",
        "INT4",
        "DECIMAL(10,2)",
        "NUMERIC(18, 4)",
        "FLOAT",
        "float64",
        "DOUBLE",
        "DOUBLE PRECISION",
        "REAL",
        "DATE",
        "TIME",
        "TIMETZ",
        "TIME WITH TIME ZONE",
        "TIMESTAMP",
        "TIMESTAMP_NS",
        "TIMESTAMP_MS",
        "TIMESTAMP_S",
        "TIMESTAMPTZ",
        "TIMESTAMP WITH TIME ZONE",
        "timestamp[us, tz=UTC]",
        "datetime64[ns]",
        "BOOLEAN",
        "bool",
        "UUID",
        "INTERVAL",
        " bigint ",
    ],
)
def test_allow_listed_dtypes_are_plain(dtype: str) -> None:
    assert classify(col("memo", dtype=dtype, distinct=900)) is Sensitivity.PLAIN


@pytest.mark.parametrize("name", ["email_verified", "has_email", "is_resident", "name"])
@pytest.mark.parametrize("dtype", ["BOOLEAN", "bool"])
def test_boolean_is_never_sensitive_by_name(name: str, dtype: str) -> None:
    assert classify(col(name, dtype=dtype)) is Sensitivity.PLAIN


def test_override_still_wins_for_boolean() -> None:
    profile = col("has_email", dtype="BOOLEAN")
    assert classify(profile, override=Sensitivity.SENSITIVE) is Sensitivity.SENSITIVE


def test_numeric_column_with_sensitive_name_is_sensitive() -> None:
    assert classify(col("phone", dtype="BIGINT")) is Sensitivity.SENSITIVE


@pytest.mark.parametrize("field", ["distinct_count", "row_count"])
def test_counts_must_not_be_negative(field: str) -> None:
    with pytest.raises(ValueError):
        ColumnProfile.model_validate({"name": "a", "dtype": "VARCHAR", field: -1})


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
        ("columns:\n  orders.memo: plain\n  orders.memo: sensitive\n", "duplicate key"),
        ("columns:\n  orders.memo: plain\n  orders.memo: plain\n", "duplicate key"),
        ("columns: {}\ncolumns: {}\n", "duplicate key"),
        ("columns:\n  'orders.*': plain\n", "'orders.*'"),
        ("columns:\n  'orders.me?o': plain\n", "'orders.me?o'"),
        ("columns:\n  '*.[ab]': plain\n", "'*.[ab]'"),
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


def test_merge_keys_are_not_duplicates(tmp_path: Path) -> None:
    text = "columns:\n  <<: {'*.memo': sensitive}\n  orders.memo: plain\n"
    o = load_overrides(_write(tmp_path, text))
    assert o.lookup("users", "memo") is Sensitivity.SENSITIVE


def test_unhashable_key_raises(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="sensitivity.yaml"):
        load_overrides(_write(tmp_path, "columns:\n  ? [a, b]\n  : plain\n"))


# --- count-based categorical rule and secret samples ---------------------------------


def test_repeated_values_in_a_small_table_are_categorical() -> None:
    # 2 distinct over 7 rows (ratio 0.29) but every value repeats at least 3 times.
    profile = col("category", samples=("hardware", "software"), distinct=2, rows=7, min_count=3)
    assert classify(profile) is Sensitivity.CATEGORICAL


def test_all_unique_values_are_free_text() -> None:
    assert classify(col("label", distinct=3, rows=3, min_count=1)) is Sensitivity.FREE_TEXT


def test_sparse_unique_values_are_free_text() -> None:
    # A mostly-null column: 3 non-null rows, each value once.
    assert classify(col("memo", distinct=3, rows=3, min_count=1)) is Sensitivity.FREE_TEXT


def test_min_count_does_not_lift_the_distinct_cap() -> None:
    assert classify(col("code", distinct=51, rows=200, min_count=3)) is Sensitivity.FREE_TEXT


def test_min_value_count_must_not_be_negative() -> None:
    with pytest.raises(ValueError):
        col("status", min_count=-1)


@pytest.mark.parametrize(
    "secret", ["sk-ant-" + "a" * 30, "ghp_" + "A" * 36, "AKIAABCDEFGHIJKLMNOP"]
)
def test_secret_sample_is_sensitive(secret: str) -> None:
    profile = col("status", samples=("paid", secret), distinct=2, rows=100, min_count=2)
    assert classify(profile) is Sensitivity.SENSITIVE


def test_original_items_keep_the_key_as_written(tmp_path: Path) -> None:
    o = load_overrides(
        _write(tmp_path, "columns:\n  orders.cardNo: plain\n  '*.homeAddr': sensitive\n")
    )
    assert o.original_items() == (
        ("*.homeAddr", Sensitivity.SENSITIVE),
        ("orders.cardNo", Sensitivity.PLAIN),
    )
    assert o.items() == (
        ("*.homeaddr", Sensitivity.SENSITIVE),
        ("orders.cardno", Sensitivity.PLAIN),
    )
    assert o.lookup("ORDERS", "CARDNO") is Sensitivity.PLAIN


def _lookup(name: str, values: list[str], *, rows: int | None = None) -> ColumnProfile:
    return ColumnProfile(
        name=name,
        dtype="VARCHAR",
        samples=tuple(values),
        distinct_count=len(values),
        row_count=len(values) if rows is None else rows,
        min_value_count=1,
    )


PRODUCTS = ["Keyboard", "Monitor", "VPN Subscription", "Cloud Credits", "IDE License"]


def test_label_column_of_small_lookup_table_is_categorical() -> None:
    assert classify(_lookup("product_name", PRODUCTS)) is Sensitivity.CATEGORICAL
    assert classify(_lookup("title", ["Intro", "Advanced SQL"])) is Sensitivity.CATEGORICAL


def test_label_rule_keeps_person_names_sensitive() -> None:
    assert classify(_lookup("name", ["cust_001", "cust_002"])) is Sensitivity.SENSITIVE
    assert classify(_lookup("customer_name", ["Kim", "Lee"])) is Sensitivity.SENSITIVE


def test_label_rule_needs_a_label_word_short_values_and_a_small_table() -> None:
    assert classify(_lookup("memo", PRODUCTS)) is Sensitivity.FREE_TEXT
    sentence = "please leave the parcel at the door after six"
    assert classify(_lookup("product_name", [*PRODUCTS, sentence])) is Sensitivity.FREE_TEXT
    thirty = [f"Item {i}" for i in range(30)]  # 30 of 100 rows: not a small lookup table
    assert classify(_lookup("product_name", thirty, rows=100)) is Sensitivity.FREE_TEXT
    partial = _lookup("product_name", PRODUCTS).model_copy(update={"distinct_count": 9})
    assert classify(partial) is Sensitivity.FREE_TEXT  # not every value was seen


def test_label_rule_never_applies_to_a_pii_dataset() -> None:
    assert classify(_lookup("product_name", PRODUCTS), dataset_pii=True) is Sensitivity.SENSITIVE


def test_label_with_a_pii_value_is_sensitive() -> None:
    profile = _lookup("product_name", [*PRODUCTS, "kim@example.com"])
    assert classify(profile) is Sensitivity.SENSITIVE
