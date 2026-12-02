import os
from pathlib import Path
from typing import Protocol

import duckdb
import pytest

from augur.catalog import Catalog
from augur.generate import (
    allowed_dirs,
    ask,
    execute,
    extract_sql,
    is_select,
    known_identifiers,
    safe_error,
)
from augur.llm import Completion, FakeProvider


class RecordingProvider(Protocol):
    """conftest's recording FakeProvider: every user prompt, in order."""

    name: str
    prompts: list[str]

    def complete(self, system: str, user: str) -> Completion: ...


def test_extract_sql_strips_fence_and_semicolon() -> None:
    assert extract_sql("```sql\nSELECT 1;\n```") == "SELECT 1"
    assert extract_sql("SELECT 2") == "SELECT 2"


def test_is_select_blocks_dml() -> None:
    assert is_select("WITH x AS (SELECT 1) SELECT * FROM x")
    assert not is_select("DELETE FROM t")


def test_ask_success_records_trace(catalog: Catalog) -> None:
    orders = catalog.get("orders")
    assert orders is not None
    prov = FakeProvider({"How many orders": f"SELECT count(*) FROM '{orders.path}'"})
    trace, rows = ask("How many orders are there?", catalog, prov)
    assert trace.executed and trace.error is None and rows == [(400,)]
    assert trace.retrieved_tables[0] == "orders" and trace.repair_attempts == 0


def test_ask_non_select_is_rejected_before_execution(catalog: Catalog) -> None:
    prov = FakeProvider({"Delete": "DELETE FROM './x.parquet'"})
    trace, rows = ask("Delete all orders", catalog, prov)
    assert (
        not trace.executed and trace.error and trace.error.startswith("NON_SELECT") and rows == []
    )


def test_ask_repairs_once_then_gives_up(catalog: Catalog) -> None:
    orders = catalog.get("orders")
    assert orders is not None
    bad = f"SELECT nope FROM '{orders.path}'"
    prov = FakeProvider({"Fixed SQL": bad, "How many": bad})  # 수정 요청에도 같은 오답
    trace, rows = ask("How many orders?", catalog, prov)
    assert not trace.executed and trace.repair_attempts == 1 and len(trace.repair_raw) == 1
    assert trace.error and "nope" in trace.error and rows == []


GUARD_BYPASSES = [
    "-- totals\nCOPY (SELECT 42) TO 'a.csv'",
    "/* totals */ COPY (SELECT 42) TO 'b.csv'",
    "SELECT 1; COPY (SELECT 42) TO 'c.csv'",
    "EXPLAIN ANALYZE COPY (SELECT 42) TO 'd.csv'",
    "-- x\nATTACH 'e.db' AS e; CREATE TABLE e.t AS SELECT 1 AS a",
    "SELECT 1; DROP TABLE t",
]


@pytest.mark.parametrize("sql", GUARD_BYPASSES)
def test_is_select_blocks_comment_multi_statement_and_explain(sql: str) -> None:
    assert not is_select(sql)


def test_is_select_keeps_parse_errors_for_exec_error() -> None:
    assert is_select("SELEC count(*) FROM t")  # 실행 단계의 EXEC_ERROR로 남긴다
    assert is_select("(SELECT 1) UNION ALL (SELECT 2)")
    assert not is_select("   ")


@pytest.mark.parametrize("sql", GUARD_BYPASSES)
def test_ask_rejects_bypass_and_writes_nothing(
    sql: str, catalog: Catalog, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    trace, rows = ask("How many orders?", catalog, FakeProvider({"How many": sql}))
    assert trace.error and trace.error.startswith("NON_SELECT") and rows == []
    assert list(tmp_path.iterdir()) == []


def test_execute_reads_catalog_dirs_only(catalog: Catalog, tmp_path: Path) -> None:
    orders = catalog.get("orders")
    assert orders is not None
    dirs = allowed_dirs(catalog)
    _, rows = execute(f"SELECT count(*) FROM '{orders.path}'", dirs=dirs)
    assert rows == [(400,)]
    outside = tmp_path / "secret.csv"
    outside.write_text("a\n1\n", encoding="utf-8")
    with pytest.raises(duckdb.Error, match="Permission"):
        execute(f"SELECT * FROM read_csv('{outside.as_posix()}')", dirs=dirs)
    with pytest.raises(duckdb.Error, match="Permission"):
        execute("SELECT * FROM 'https://example.com/x.csv'", dirs=dirs)
    with pytest.raises(duckdb.Error):
        execute("SET enable_external_access = true", dirs=dirs)  # 잠긴 설정


def test_allowed_dirs_strips_glob(tmp_path: Path) -> None:
    from augur.catalog import Catalog as Cat
    from augur.catalog import SchemaDoc

    docs = (
        SchemaDoc(table="a", path=f"{tmp_path}/a/*.parquet", row_count=0, columns=()),
        SchemaDoc(table="b", path=f"{tmp_path}/b/part-0.parquet", row_count=0, columns=()),
    )
    got = allowed_dirs(Cat(tables=docs))
    assert got == tuple(sorted(os.path.join(str(tmp_path / n), "") for n in ("a", "b")))


# --- G3: values in DuckDB errors never reach the LLM ---------------------------------


def test_repair_prompt_masks_values(
    pii_catalog: Catalog, fake_provider_failing_once: RecordingProvider
) -> None:
    prov = fake_provider_failing_once
    trace, rows = ask("How many contacts?", pii_catalog, prov)

    assert trace.repair_attempts == 1 and trace.executed and rows == [(3,)]
    assert len(prov.prompts) == 2
    assert "kim@example.com" not in prov.prompts[0]  # sensitive column: no samples
    assert "kim@example.com" not in prov.prompts[1]
    assert "Could not convert string '***' to INT32" in prov.prompts[1]


def test_trace_error_is_masked(
    pii_catalog: Catalog, fake_provider_failing_once: RecordingProvider
) -> None:
    people = pii_catalog.get("people")
    assert people is not None
    bad = f"SELECT CAST(contact AS INTEGER) FROM '{people.path}'"
    trace, _ = ask("How many contacts?", pii_catalog, FakeProvider({"How many": bad}))

    assert trace.error is not None and "kim@example.com" not in trace.error
    assert "Could not convert string '***' to INT32" in trace.error
    assert "kim@example.com" not in trace.to_json()


def test_repair_error_text_pinned() -> None:
    # Review Focus #5: the exact DuckDB wording, masked by the same helper ask() uses.
    raw = "Conversion Error: Could not convert string 'kim@example.com' to INT32"
    assert safe_error(raw) == "Conversion Error: Could not convert string '***' to INT32"


ANTHROPIC_KEY = "sk-ant-api03-" + "x" * 40
GITHUB_TOKEN = "ghp_" + "A" * 36


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        (f"Conversion Error: Could not convert string '{ANTHROPIC_KEY}' to INT32", ANTHROPIC_KEY),
        (f"Conversion Error: Could not convert string '{GITHUB_TOKEN}' to INT32", GITHUB_TOKEN),
        (f"Invalid Input Error: token {GITHUB_TOKEN} rejected", GITHUB_TOKEN),
        ("Conversion Error: Could not convert string 'Kim Minsu' to DOUBLE", "Kim Minsu"),
        ('Invalid Input Error: Malformed JSON at byte 0 of input. Input: "kim lee"', "kim lee"),
        ("Conversion Error: Could not convert string 'it''s me' to INT32", "s me"),
    ],
)
def test_safe_error_masks_quoted_literals_and_secrets(raw: str, leaked: str) -> None:
    masked = safe_error(raw)
    assert leaked not in masked and "***" in masked


def test_safe_error_masks_quoted_literals_exactly() -> None:
    assert safe_error("Could not convert string 'Kim Minsu' to DOUBLE") == (
        "Could not convert string '***' to DOUBLE"
    )
    assert safe_error('Malformed JSON. Input: "kim lee"') == 'Malformed JSON. Input: "***"'


def test_safe_error_keeps_known_identifiers(catalog: Catalog) -> None:
    orders = catalog.get("orders")
    assert orders is not None
    raw = (
        'Binder Error: Referenced column "Status2" not found in FROM clause!'
        ' Candidate bindings: "status", "ORDERS.amount"'
        f" in '{orders.path}'\nLINE 1: second line is dropped"
    )
    masked = safe_error(raw, known_identifiers(catalog))
    assert '"status"' in masked and f"'{orders.path}'" in masked
    assert '"Status2"' not in masked and "second line" not in masked


def test_known_identifiers_include_sql_words(catalog: Catalog) -> None:
    known = known_identifiers(catalog, "SELECT nope, 'paid' FROM t")
    assert {"nope", "paid", "orders", "status"} <= known


def test_trace_error_keeps_identifiers_the_llm_wrote(pii_catalog: Catalog) -> None:
    people = pii_catalog.get("people")
    assert people is not None
    bad = f"SELECT missing_col FROM '{people.path}'"
    trace, _ = ask("How many contacts?", pii_catalog, FakeProvider({"How many": bad}))
    assert trace.error is not None and '"missing_col"' in trace.error
