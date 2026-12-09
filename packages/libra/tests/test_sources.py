import subprocess
from pathlib import Path

import pytest

from arsenal_core.errors import FatalError
from libra.sources import clean, load_pair


def test_clean_keeps_sql_and_drops_semicolon() -> None:
    assert clean("WITH a AS (SELECT 1 x) SELECT * FROM a;\n", "q", "duckdb") == (
        "WITH a AS (SELECT 1 x) SELECT * FROM a"
    )


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("DELETE FROM t", "must be a query"),
        ("CREATE TABLE t (x INT)", "must be a query"),
        ("DROP TABLE t", "must be a query"),
        ("SELECT 1; SELECT 2", "exactly one statement"),
        ("SELECT * FROM {{ ref('orders') }}", "dbt compile"),
        ("SELECT FROM WHERE (", "could not be parsed"),
    ],
)
def test_clean_refuses_non_queries(sql: str, message: str) -> None:
    with pytest.raises(FatalError, match=message):
        clean(sql, "q", "duckdb")


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE analytics.t AS SELECT a, sum(b) AS b FROM s GROUP BY 1;",
        "create or replace view v as select a, sum(b) as b from s group by 1",
        "INSERT INTO analytics.t SELECT a, sum(b) AS b FROM s GROUP BY 1",
    ],
)
def test_clean_takes_the_query_out_of_a_model(sql: str) -> None:
    query = clean(sql, "q", "duckdb")
    assert query.upper().startswith("SELECT A, SUM(B) AS B FROM S")
    assert "CREATE" not in query.upper() and "INSERT" not in query.upper()


def test_clean_accepts_databricks_and_snowflake_sql() -> None:
    clean("SELECT `a b` FROM cat.sch.t", "q", "databricks")
    clean('SELECT "A" FROM DB.SCH.T QUALIFY ROW_NUMBER() OVER (ORDER BY 1) = 1', "q", "snowflake")


def test_load_pair_from_files(tmp_path: Path) -> None:
    (tmp_path / "a.sql").write_text("SELECT 1")
    (tmp_path / "b.sql").write_text("SELECT 2")
    pair = load_pair(None, tmp_path / "a.sql", tmp_path / "b.sql", None)
    assert (pair.before, pair.after) == ("SELECT 1", "SELECT 2")


def test_load_pair_from_git(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "models").mkdir()
    model = tmp_path / "models" / "m.sql"
    model.write_text("SELECT 1 AS x")
    git("add", ".")
    git("commit", "-qm", "init")
    model.write_text("SELECT 2 AS x")
    pair = load_pair(model, None, None, "HEAD")
    assert (pair.before, pair.after) == ("SELECT 1 AS x", "SELECT 2 AS x")
    assert pair.before_label.startswith("HEAD:")
    with pytest.raises(FatalError, match="git show"):
        load_pair(model, None, None, "no-such-ref")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ((None, None, None, None), "give --before and --after"),
        ((Path("x.sql"), Path("a"), None, "HEAD"), "--git takes one SQL file"),
    ],
)
def test_load_pair_argument_errors(
    args: tuple[Path | None, Path | None, Path | None, str | None], message: str
) -> None:
    with pytest.raises(FatalError, match=message):
        load_pair(*args)


def test_unreadable_file(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="cannot read"):
        load_pair(None, tmp_path / "missing.sql", tmp_path / "missing.sql", None)
