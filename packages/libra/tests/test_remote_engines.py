"""libra --source with fons redshift, trino and presto sources."""

import importlib
from pathlib import Path
from typing import Any

import pytest
import sqlglot

from arsenal_core.errors import FatalError
from libra.compare import Builder, Query
from libra.engines import Column, PrestoEngine, RedshiftEngine, TrinoEngine, connect


class Cursor:
    description = [("id", 23), ("amount", 1700)]

    def __init__(self, log: list[str]) -> None:
        self.log = log

    def execute(self, sql: str) -> None:
        self.log.append(sql)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(1, 2)]

    def close(self) -> None:
        pass


class Connection:
    def __init__(self) -> None:
        self.log: list[str] = []
        self.rolled_back = self.closed = False

    def cursor(self) -> Cursor:
        return Cursor(self.log)

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def fons_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "fons"
    home.mkdir()
    monkeypatch.setenv("FONS_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    return home


def register(home: Path, body: str) -> None:
    (home / "sources.yaml").write_text(f"version: 1\nsources:\n{body}", encoding="utf-8")


def test_redshift_maps_type_oids_and_rolls_back() -> None:
    conn = Connection()
    engine = RedshiftEngine({}, 10, connection=conn)
    assert engine.columns("select 1") == [Column("id", "integer"), Column("amount", "numeric")]
    engine.close()
    assert conn.rolled_back and conn.closed


@pytest.mark.parametrize(
    ("kind", "url", "cls"),
    [
        ("redshift", "redshift://me:${FONS_T_PW}@cl/dev", RedshiftEngine),
        ("trino", "trino://me:${FONS_T_PW}@trino/hive/default", TrinoEngine),
        ("presto", "presto+http://me@presto/hive", PrestoEngine),
    ],
)
def test_source_picks_the_remote_engine(
    fons_home: Path, monkeypatch: pytest.MonkeyPatch, kind: str, url: str, cls: type
) -> None:
    monkeypatch.setenv("FONS_T_PW", "pw-123")
    register(fons_home, f"  wh: {{kind: {kind}, url: '{url}'}}\n")
    seen: dict[str, Any] = {}

    def fake(self: Any, args: dict[str, Any], timeout: int) -> None:
        seen.update(args)
        self._conn = Connection()

    monkeypatch.setattr(cls, "__init__", fake)
    engine = connect("duckdb", None, 10, source="wh")
    assert type(engine) is cls
    assert seen["user"] == "me"


def test_connect_error_hides_the_password(fons_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FONS_T_PW", "hunter2-secret")
    register(fons_home, "  wh: {kind: trino, url: 'trino://me:${FONS_T_PW}@trino/hive'}\n")

    def boom(self: Any, args: dict[str, Any], timeout: int) -> None:
        raise FatalError(f"warehouse error: auth failed for {args['password']}")

    monkeypatch.setattr(TrinoEngine, "__init__", boom)
    with pytest.raises(FatalError) as caught:
        connect("duckdb", None, 10, source="wh")
    assert "hunter2" not in str(caught.value)


def test_missing_driver_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", missing)
    with pytest.raises(FatalError, match="de-libra\\[trino\\]"):
        TrinoEngine({"host": "h", "user": "u"}, 10)


@pytest.mark.parametrize("dialect", ["redshift", "trino", "presto"])
def test_comparison_sql_parses_in_each_dialect(dialect: str) -> None:
    before = Query("SELECT id, amount, note FROM sales.orders", None)
    after = Query("SELECT id, amount * 2 AS amount, note FROM sales.orders", None)
    builder = Builder(dialect, before, after)
    columns = [Column("id", "integer"), Column("amount", "numeric"), Column("note", "varchar")]
    for sql in (
        builder.profile("libra_before", columns, ["id"]),
        builder.keys(["id"]),
        builder.changes(["id"], ["amount", "note"]),
    ):
        if dialect == "redshift":  # sqlglot cannot read APPROXIMATE COUNT(DISTINCT ...)
            assert "APPROXIMATE COUNT(DISTINCT" in sql or "APPROXIMATE" not in sql
            sql = sql.replace("APPROXIMATE COUNT(DISTINCT", "COUNT(DISTINCT")
            assert "IS DISTINCT FROM" not in sql
        else:
            assert "APPROX_DISTINCT(" in sql or "distinct_" not in sql
        assert len(sqlglot.parse(sql, read=dialect)) == 1
