import importlib
from typing import Any

import pytest

from arsenal_core.errors import FatalError, MissingEnvError
from libra.engines import DatabricksEngine, DuckDBEngine, SnowflakeEngine, connect


def returning(module: object) -> Any:
    def load(name: str) -> object:
        del name
        return module

    return load


class FakeCursor:
    def __init__(self, log: list[str], fail: bool) -> None:
        self.log, self.fail = log, fail
        self.description: list[tuple[Any, ...]] = [("ID", 0), ("NAME", 2)]

    def execute(self, sql: str) -> None:
        if self.fail and not sql.startswith("SET"):
            raise RuntimeError("bad thing\nsecret=dsn")
        self.log.append(sql)

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [(1, "a")]

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, fail: bool = False) -> None:
        self.log: list[str] = []
        self.fail = fail
        self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.log, self.fail)

    def close(self) -> None:
        self.closed = True


def test_databricks_sets_timeout_and_reads_rows() -> None:
    conn = FakeConnection()
    engine = DatabricksEngine(timeout=30, connection=conn)
    assert conn.log == ["SET STATEMENT_TIMEOUT = 30"]
    assert engine.rows("SELECT 1") == [(1, "a")]
    assert [c.name for c in engine.columns("SELECT 1")] == ["ID", "NAME"]
    assert "LIMIT 0" in conn.log[-1]
    engine.close()
    assert conn.closed


def test_snowflake_maps_type_codes() -> None:
    engine = SnowflakeEngine(connection=FakeConnection())
    engine._names = {0: "FIXED", 2: "TEXT"}  # pyright: ignore[reportPrivateUsage]
    assert [c.type for c in engine.columns("SELECT 1")] == ["FIXED", "TEXT"]


def test_driver_errors_keep_only_the_first_line() -> None:
    engine = SnowflakeEngine(connection=FakeConnection(fail=True))
    with pytest.raises(FatalError) as caught:
        engine.rows("SELECT 1")
    assert str(caught.value) == "warehouse error: bad thing"
    with pytest.raises(FatalError, match="bad thing"):
        engine.columns("SELECT 1")


def test_missing_driver_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", refuse)
    with pytest.raises(FatalError, match=r"de-libra\[databricks\]"):
        DatabricksEngine()
    with pytest.raises(FatalError, match=r"de-libra\[snowflake\]"):
        SnowflakeEngine()


def test_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    class Module:
        @staticmethod
        def connect(**_: Any) -> FakeConnection:
            return FakeConnection()

    monkeypatch.setattr(importlib, "import_module", returning(Module))
    monkeypatch.delenv("DATABRICKS_SERVER_HOSTNAME", raising=False)
    with pytest.raises(MissingEnvError):
        DatabricksEngine()
    monkeypatch.delenv("SNOWFLAKE_ACCOUNT", raising=False)
    with pytest.raises(MissingEnvError):
        SnowflakeEngine()


def test_connect_with_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Module:
        FIELD_ID_TO_NAME = {0: "FIXED"}

        @staticmethod
        def connect(**kwargs: Any) -> FakeConnection:
            seen.update(kwargs)
            return FakeConnection()

    monkeypatch.setattr(importlib, "import_module", returning(Module))
    for name in ("HTTP_PATH", "TOKEN"):
        monkeypatch.setenv(f"DATABRICKS_{name}", "x")
    monkeypatch.setenv("DATABRICKS_SERVER_HOSTNAME", "https://x/")
    for name in ("ACCOUNT", "USER", "PASSWORD", "WAREHOUSE"):
        monkeypatch.setenv(f"SNOWFLAKE_{name}", "x")
    assert connect("databricks", None, 5).dialect == "databricks"
    assert seen["user_agent_entry"] == "de-libra"
    assert seen["server_hostname"] == "x"
    snowflake = connect("snowflake", None, 5)
    assert snowflake.dialect == "snowflake"
    assert seen["warehouse"] == "x"
    assert seen["session_parameters"]["STATEMENT_TIMEOUT_IN_SECONDS"] == 5


def test_connect_errors() -> None:
    with pytest.raises(FatalError, match="--database applies"):
        connect("databricks", "x.duckdb", 5)
    with pytest.raises(FatalError, match="unknown engine"):
        connect("oracle", None, 5)
    with pytest.raises(FatalError, match="warehouse error"):
        DuckDBEngine("/nonexistent/dir/w.duckdb")
    engine = connect("duckdb", None, 5)
    with pytest.raises(FatalError, match="warehouse error"):
        engine.rows("SELECT * FROM nope")
