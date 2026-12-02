"""Pilum's remaining egress paths: plain-typed columns, source errors and plan sample keys."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from arsenal_core.security import Overrides
from pilum.cli import app
from pilum.diff import read_source
from pilum.sensitive import blocked_columns
from pilum.spec import DispatchSpec, SourceSpec

runner = CliRunner()


def _spec(key: list[str]) -> DispatchSpec:
    return DispatchSpec.model_validate(
        {
            "name": "events",
            "source": {"type": "parquet", "path": "data/x"},
            "key": key,
            "destination": {"type": "http", "url": "https://api.test/x"},
        }
    )


def test_snowflake_ids_and_microsecond_timestamps_are_plain() -> None:
    rows: list[dict[str, Any]] = [
        {
            "id": i,
            "message_id": 1175928471542345729 + i * 4194304,
            "ts_us": 1733097600000000 + i * 1000003,
        }
        for i in range(50)
    ]
    assert blocked_columns(_spec(["id"]), rows, Overrides.empty()) == ()


def test_a_number_shaped_like_a_resident_number_is_plain() -> None:
    rows: list[dict[str, Any]] = [{"id": 1, "seq": 9001011234567}]
    assert blocked_columns(_spec(["id"]), rows, Overrides.empty()) == ()


def test_the_same_digits_as_text_are_still_sensitive() -> None:
    rows: list[dict[str, Any]] = [{"id": 1, "seq": "900101-1234567"}]
    assert blocked_columns(_spec(["id"]), rows, Overrides.empty()) == ("seq",)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT CAST('kim@example.com' AS INTEGER) AS x",
        "SELECT CAST('010-1234-5678 AKIAIOSFODNN7EXAMPLE' AS INTEGER) AS x",
    ],
)
def test_source_errors_do_not_quote_values(sql: str) -> None:
    with pytest.raises(FatalError) as excinfo:
        read_source(SourceSpec(type="query", sql=sql))
    message = str(excinfo.value)
    assert message.startswith("cannot read dispatch source:")
    for leaked in ("kim@example.com", "010-1234-5678", "AKIAIOSFODNN7EXAMPLE"):
        assert leaked not in message
    assert "\n" not in message
    assert excinfo.value.__cause__ is None and excinfo.value.__suppress_context__


def test_plan_sample_keys_mask_sensitive_key_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "data" / "x"
    data.mkdir(parents=True)
    rows = [{"email": f"user{i}@example.com", "n": i} for i in range(3)]
    pq.write_table(pa.Table.from_pylist(rows), data / "part-0.parquet")  # pyright: ignore[reportUnknownMemberType]
    raw = {
        "name": "contacts",
        "source": {"type": "parquet", "path": str(data)},
        "key": ["email"],
        "state_dir": str(tmp_path / ".arsenal"),
        "destination": {"type": "http", "url": "https://api.test/x"},
        "safety": {"allow_sensitive": ["email"]},
    }
    spec_path = tmp_path / "d.yaml"
    spec_path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    result = runner.invoke(app, ["plan", str(spec_path)])

    assert result.exit_code == 0, result.output
    assert "@example.com" not in result.output
    assert json.loads(result.stdout)["sample_keys"]["insert"][0] == {"email": "***"}
