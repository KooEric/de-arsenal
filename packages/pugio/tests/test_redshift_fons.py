"""Redshift sink and transfer endpoints that name a fons source with `from:`."""

import importlib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.spec.models import RedshiftSinkSpec
from pugio.sinks import redshift
from pugio.transfer.spec import TransferSpec
from pugio.transfer.units import plan_units


@pytest.fixture
def fons_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "fons"
    home.mkdir()
    monkeypatch.setenv("FONS_HOME", str(home))
    monkeypatch.chdir(tmp_path)
    (home / "sources.yaml").write_text(
        "version: 1\nsources:\n"
        "  wh: {kind: redshift, url: 'redshift://loader:${FONS_T_RS_PW}@cl.example.com:5439/dev'}\n"
        "  pg: {kind: postgres, url: 'postgres://x@h/db'}\n",
        encoding="utf-8",
    )
    return home


def sink(**overrides: Any) -> RedshiftSinkSpec:
    raw: dict[str, Any] = {"type": "redshift", "table": "orders", "merge_key": ["id"]}
    raw.update(overrides)
    return RedshiftSinkSpec.model_validate(raw)


def test_sink_takes_from_or_dsn_env_but_not_both() -> None:
    assert sink(**{"from": "wh"}).from_ == "wh"
    assert sink(dsn_env="RS").dsn_env == "RS"
    for bad in ({}, {"from": "wh", "dsn_env": "RS"}):
        with pytest.raises(ValidationError, match="dsn_env"):
            sink(**bad)


def test_connect_reads_the_fons_source(fons_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FONS_T_RS_PW", "pw-s3cret")
    seen: dict[str, Any] = {}

    class Driver:
        @staticmethod
        def connect(**kwargs: Any) -> str:
            seen.update(kwargs)
            return "conn"

    def load(name: str) -> type[Driver]:
        del name
        return Driver

    monkeypatch.setattr(importlib, "import_module", load)
    secrets: list[str] = []
    assert redshift.connect_redshift(None, "redshift sink", secrets, "wh") == "conn"
    assert seen["user"] == "loader" and seen["password"] == "pw-s3cret"
    assert "pw-s3cret" in secrets  # so a failed connect can mask it


def test_connect_refuses_a_non_redshift_source(fons_home: Path) -> None:
    with pytest.raises(FatalError, match="redshift"):
        redshift.connect_redshift(None, "redshift sink", [], "pg")


def test_transfer_target_from_fons(tmp_path: Path) -> None:
    spec = TransferSpec.model_validate(
        {
            "name": "t",
            "state_dir": str(tmp_path),
            "source": {
                "engine": "redshift",
                "from": "wh",
                "iam_role_env": "R",
                "query": "SELECT 1",
            },
            "staging_path": "s3://bucket/stage",
            "target": {"from": "wh", "table": "s.t", "iam_role_env": "R"},
        }
    )
    assert spec.source.engine == "redshift" and spec.target.from_ == "wh"
    assert plan_units(spec)  # the unit identity accepts a fons target
    with pytest.raises(ValidationError, match="dsn_env"):
        TransferSpec.model_validate(
            {
                "name": "t",
                "source": {"engine": "hive", "dsn_env": "H", "query": "SELECT 1"},
                "staging_path": "s3://bucket/stage",
                "target": {"table": "s.t", "iam_role_env": "R"},
            }
        )
