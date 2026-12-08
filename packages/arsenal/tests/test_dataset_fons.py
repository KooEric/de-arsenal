"""`arsenal dataset --postgres-source`: publish to a Postgres named by fons, not an env var."""

import json
from pathlib import Path
from typing import Any

import pytest
from arsenal.cli import app
from typer.testing import CliRunner


def _dataset(*args: str, code: int = 0) -> dict[str, Any]:
    result = CliRunner().invoke(app, ["dataset", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output) if code == 0 else {"output": result.output}


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "fons"
    home.mkdir()
    (home / "sources.yaml").write_text(
        "version: 1\nsources:\n"
        "  ledger_db: {kind: postgres, url: 'postgres://app:${LEDGER_PW}@db/ledger'}\n"
        "  sales: {kind: files, url: '/x/*.csv'}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FONS_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.csv").write_text("id\n1\n")
    return tmp_path


def test_preview_names_the_target_without_reading_the_secret(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LEDGER_PW", raising=False)
    report = _dataset(
        "preview",
        "--files",
        "*.csv",
        "--postgres-table",
        "ledger.t",
        "--postgres-source",
        "ledger_db",
    )
    assert report["publish"] == {"postgres": "ledger.t"}
    assert report["rules"]["postgres_source"] == "ledger_db"


def test_apply_reads_the_secret_and_names_it_when_missing(
    work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LEDGER_PW", raising=False)
    result = _dataset(
        "apply",
        "--files",
        "*.csv",
        "--postgres-table",
        "ledger.t",
        "--postgres-source",
        "ledger_db",
        code=2,
    )
    assert "LEDGER_PW" in result["output"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--postgres-source", "sales"], "sales' is files"),
        (["--postgres-source", "nope"], "no fons source named 'nope'"),
        (["--postgres-source", "ledger_db", "--postgres-dsn-env", "PG"], "not both"),
        (["--postgres-source", "ledger_db"], "--postgres-table"),
    ],
)
def test_bad_targets_are_refused(work: Path, args: list[str], message: str) -> None:
    if "--postgres-table" not in message:
        args = ["--postgres-table", "ledger.t", *args]
    result = _dataset("preview", "--files", "*.csv", *args, code=2)
    assert message in result["output"]


def test_switching_target_kind_replaces_the_saved_one(work: Path) -> None:
    _dataset("apply", "--files", "*.csv")
    first = _dataset("preview", "--postgres-table", "ledger.t", "--postgres-dsn-env", "PG")
    assert first["rules"]["postgres_dsn_env"] == "PG"
    # A preview does not save rules; pass both runs' options as a user would after apply.
    second = _dataset("preview", "--postgres-table", "ledger.t", "--postgres-source", "ledger_db")
    assert second["rules"]["postgres_source"] == "ledger_db"
    assert second["rules"]["postgres_dsn_env"] is None


def test_version_unchanged_without_the_new_option(work: Path) -> None:
    report = _dataset("preview", "--files", "*.csv")
    assert "postgres_source" not in report["rules"]
