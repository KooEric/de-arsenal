import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from libra.cli import app
from libra.engines import SQLiteEngine, connect

runner = CliRunner()

# SQLite's own date functions, as a D1 report would write them; DuckDB has neither.
OLD = (
    "SELECT count(*) AS signed_up, "
    "sum(julianday('2026-12-09') - julianday(created_at) >= 7) AS mature "
    "FROM users WHERE provider <> 'test'"
)
NEW = (
    "SELECT count(*) AS signed_up, "
    "sum(created_at <= date('2026-12-09', '-21 days')) AS mature "
    "FROM users WHERE provider <> 'test'"
)


def database(tmp_path: Path) -> str:
    path = tmp_path / "app.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER, provider TEXT, created_at TEXT, score REAL)")
    rows = [
        (i, "test" if i < 3 else "kakao", f"2026-11-{i + 1:02d} 10:00:00", i * 1.5)
        for i in range(20)
    ]
    con.executemany("INSERT INTO users VALUES (?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    return str(path)


def test_sqlite_engine_reads_types_from_values(tmp_path: Path) -> None:
    engine = connect("sqlite", database(tmp_path), 30)
    assert isinstance(engine, SQLiteEngine)
    cols = engine.columns("SELECT id, provider, score, NULL AS blank FROM users")
    assert [(c.name, c.type) for c in cols] == [
        ("id", "BIGINT"),
        ("provider", "VARCHAR"),
        ("score", "DOUBLE"),
        ("blank", "VARCHAR"),
    ]
    assert engine.rows("SELECT count(*) FROM users") == [(20,)]
    engine.close()


def test_sqlite_engine_is_read_only(tmp_path: Path) -> None:
    engine = SQLiteEngine(database(tmp_path))
    with pytest.raises(FatalError):
        engine.rows("DELETE FROM users")
    assert engine.rows("SELECT count(*) FROM users") == [(20,)]


def test_sqlite_needs_an_existing_file(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="not found"):
        connect("sqlite", str(tmp_path / "missing.sqlite"), 30)
    with pytest.raises(FatalError, match="needs --database"):
        connect("sqlite", None, 30)


def test_sqlite_diff_without_key_shows_column_totals(tmp_path: Path) -> None:
    (tmp_path / "old.sql").write_text(OLD)
    (tmp_path / "new.sql").write_text(NEW)
    args = ["diff", "--before", str(tmp_path / "old.sql"), "--after", str(tmp_path / "new.sql")]
    result = runner.invoke(app, [*args, "--engine", "sqlite", "--database", database(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "engine: sqlite" in result.output
    assert "mature" in result.output and "total 17 -> 14 (-3)" in result.output
    assert "signed_up" not in result.output  # unchanged totals stay out


def test_sqlite_diff_with_key(tmp_path: Path) -> None:
    (tmp_path / "old.sql").write_text("SELECT id, score FROM users")
    (tmp_path / "new.sql").write_text("SELECT id, score * 2 AS score FROM users WHERE id > 0")
    args = ["diff", "--before", str(tmp_path / "old.sql"), "--after", str(tmp_path / "new.sql")]
    result = runner.invoke(
        app, [*args, "--engine", "sqlite", "--database", database(tmp_path), "--key", "id"]
    )
    assert result.exit_code == 0, result.output
    assert "keys only before" in result.output
    assert "rows with changed values  19 / 19" in result.output
