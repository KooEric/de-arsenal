"""A database source named by a fons source (`from: <name>`) instead of dialect + dsn_env."""

import sqlite3
from pathlib import Path

import pytest
import yaml
from pydantic import TypeAdapter, ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.spec.models import DatabaseSourceSpec, SourceSpec
from pugio.sources.database import DatabaseSource


@pytest.fixture
def fons_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "fons"
    monkeypatch.setenv("FONS_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    return home


def register(home: Path, sources: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "sources.yaml").write_text(f"version: 1\nsources:\n{sources}", encoding="utf-8")


def make_db(path: Path, n: int) -> Path:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, v TEXT)")
    con.executemany("INSERT INTO orders VALUES (?, ?)", [(i, "x") for i in range(1, n + 1)])
    con.commit()
    con.close()
    return path


def parse(text: str) -> DatabaseSourceSpec:
    adapter: TypeAdapter[SourceSpec] = TypeAdapter(SourceSpec)
    spec = adapter.validate_python(yaml.safe_load(text))
    assert isinstance(spec, DatabaseSourceSpec)
    return spec


def test_from_reads_a_fons_sqlite_source(fons_home: Path, tmp_path: Path) -> None:
    db = make_db(tmp_path / "app.sqlite", 150)
    register(fons_home, f"  app: {{kind: sqlite, url: 'sqlite:{db}'}}\n")
    spec = parse("type: database\nfrom: app\ntable: orders\nsplit: {key: id, chunk: 100}\n")
    src = DatabaseSource(spec, pipeline="p")
    units = list(src.units())
    assert [u.unit_key for u in units] == ["id=1..101", "id=101..201"]
    rows = sum(b.num_rows for u in units if (b := src.fetch(u).batch) is not None)
    assert rows == 150


def test_from_secret_is_read_at_run_time(
    fons_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = make_db(tmp_path / "app.sqlite", 3)
    register(fons_home, "  app: {kind: sqlite, url: '${APP_DB_PATH}'}\n")
    spec = parse("type: database\nfrom: app\ntable: orders\nsplit: {key: id}\n")
    monkeypatch.delenv("APP_DB_PATH", raising=False)
    src = DatabaseSource(spec, pipeline="p")  # constructing needs no secret
    with pytest.raises(FatalError, match="APP_DB_PATH"):
        list(src.units())
    monkeypatch.setenv("APP_DB_PATH", str(db))
    assert len(list(src.units())) == 1


def test_from_rejects_a_files_source(fons_home: Path) -> None:
    register(fons_home, "  sales: {kind: files, url: '/x/*.csv'}\n")
    spec = parse("type: database\nfrom: sales\ntable: t\nsplit: {key: id}\n")
    with pytest.raises(FatalError, match="sales' is files"):
        DatabaseSource(spec, pipeline="p")


def test_from_unknown_name(fons_home: Path) -> None:
    spec = parse("type: database\nfrom: nope\ntable: t\nsplit: {key: id}\n")
    with pytest.raises(FatalError, match="no fons source named 'nope'"):
        DatabaseSource(spec, pipeline="p")


@pytest.mark.parametrize(
    "body",
    [
        "type: database\nfrom: app\ndialect: sqlite\ntable: t\nsplit: {key: id}\n",
        "type: database\nfrom: app\ndsn_env: X\ntable: t\nsplit: {key: id}\n",
        "type: database\ndialect: sqlite\ntable: t\nsplit: {key: id}\n",
        "type: database\ntable: t\nsplit: {key: id}\n",
    ],
)
def test_exactly_one_way_to_connect(body: str) -> None:
    with pytest.raises(ValidationError):
        parse(body)


def test_dialect_and_dsn_env_still_work() -> None:
    spec = parse("type: database\ndialect: postgres\ndsn_env: PG\ntable: t\nsplit: {key: id}\n")
    assert spec.from_ is None and spec.dialect == "postgres"
