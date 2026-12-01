"""`arsenal status` for transforms: projects whose input is already Parquet have no pipelines."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from arsenal import transforms
from arsenal.cli import app
from typer.testing import CliRunner

runner = CliRunner()

TWO_DAYS = 2 * 24 * 3600


def transform_project(tmp_path: Path, *, output: str = "./data/clean") -> Path:
    spec = {
        "name": "clean_orders",
        "input": "./data/raw",
        "steps": [{"dedup": ["id"]}],
        "output": output,
    }
    (tmp_path / "transform.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    (tmp_path / "arsenal.yaml").write_text(
        "name: parquet_only\ntransforms: [transform.yaml]\n", encoding="utf-8"
    )
    return tmp_path


def write_input(tmp_path: Path) -> None:
    raw = tmp_path / "data" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({"id": [1, 1, 2, 3]}), raw / "part-0.parquet")  # pyright: ignore[reportUnknownMemberType]


def write_output_directly(tmp_path: Path, *, age_seconds: float = 0) -> None:
    """What `gladius run transform.yaml` leaves behind: output, but no Arsenal record."""
    out = tmp_path / "data" / "clean"
    out.mkdir(parents=True, exist_ok=True)
    part = out / "part-0.parquet"
    pq.write_table(pa.table({"id": [1, 2]}), part)  # pyright: ignore[reportUnknownMemberType]
    if age_seconds:
        then = time.time() - age_seconds
        os.utime(part, (then, then))


def status(project: Path, *args: str) -> tuple[int, dict[str, Any]]:
    result = runner.invoke(app, ["status", "--project", str(project), *args])
    return result.exit_code, json.loads(result.stdout)


def test_fresh_transform_after_arsenal_run(tmp_path: Path) -> None:
    project = transform_project(tmp_path)
    write_input(tmp_path)
    assert runner.invoke(app, ["run", "--project", str(project)]).exit_code == 0

    code, payload = status(project, "--max-age-seconds", "3600")

    assert code == 0, payload
    assert payload["pipelines"] == [] and payload["alert"] is False
    [entry] = payload["transforms"]
    assert entry["transform"] == "clean_orders"
    assert entry["output"] == "./data/clean"
    assert entry["status"] == "ok" and entry["alert"] is False
    assert entry["rows"] == 3 and entry["files"] == 1
    assert entry["last_success_at"] is not None
    assert entry["last_failure_at"] is None
    assert entry["freshness"]["status"] == "fresh"
    assert entry["freshness"]["limit_seconds"] == 3600


def test_stale_output_alerts_only_with_a_limit(tmp_path: Path) -> None:
    project = transform_project(tmp_path)
    write_output_directly(tmp_path, age_seconds=TWO_DAYS)

    code, payload = status(project)
    assert code == 0, payload
    [entry] = payload["transforms"]
    assert entry["status"] == "ok" and "freshness" not in entry
    assert entry["last_success_source"] == "output-mtime"

    code, payload = status(project, "--max-age-seconds", "90000")
    assert code == 1
    [entry] = payload["transforms"]
    assert entry["status"] == "stale" and entry["alert"] is True
    assert entry["freshness"]["status"] == "stale"
    assert entry["freshness"]["age_seconds"] > 90000
    assert payload["alert"] is True


def test_newer_output_than_the_record_counts_as_the_last_run(tmp_path: Path) -> None:
    project = transform_project(tmp_path)
    old = "2026-01-01T00:00:00+00:00"
    transforms.write_journal(
        tmp_path, {"transform.yaml": {"last_success_at": old, "last_failure_at": None}}
    )
    write_output_directly(tmp_path)  # a later `gladius run` by hand

    code, payload = status(project, "--max-age-seconds", "3600")

    assert code == 0, payload
    entry = payload["transforms"][0]
    assert entry["last_success_at"] != old
    assert entry["last_success_source"] == "output-mtime"


def test_never_run_transform_is_reported_without_alert(tmp_path: Path) -> None:
    project = transform_project(tmp_path)

    code, payload = status(project, "--max-age-seconds", "90000")

    assert code == 0, payload
    [entry] = payload["transforms"]
    assert entry["status"] == "never-run" and entry["alert"] is False
    assert entry["rows"] is None and entry["files"] == 0
    assert entry["last_success_at"] is None
    assert entry["freshness"]["status"] == "unknown"
    assert not (tmp_path / ".arsenal").exists()  # status writes nothing


def test_failed_run_alerts_until_the_next_success(tmp_path: Path) -> None:
    project = transform_project(tmp_path)
    failed = runner.invoke(app, ["run", "--project", str(project)])  # no input Parquet yet
    assert failed.exit_code == 1

    code, payload = status(project)
    assert code == 1
    [entry] = payload["transforms"]
    assert entry["status"] == "failed" and entry["alert"] is True
    assert "no Parquet files" in entry["error"]
    assert payload["alert"] is True

    write_input(tmp_path)
    assert runner.invoke(app, ["run", "--project", str(project)]).exit_code == 0
    code, payload = status(project)
    assert code == 0, payload
    entry = payload["transforms"][0]
    assert entry["status"] == "ok" and entry["error"] is None
    assert entry["last_failure_at"] is not None  # history is kept, the alert is not


def test_remote_output_reports_the_record_only(tmp_path: Path) -> None:
    project = transform_project(tmp_path, output="s3://bucket/clean")

    code, payload = status(project, "--max-age-seconds", "90000")

    assert code == 0, payload
    entry = payload["transforms"][0]
    assert entry["output"] == "s3://bucket/clean"
    assert entry["status"] == "never-run" and entry["rows"] is None


def test_dbt_reference_is_named_and_uses_the_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "arsenal.yaml").write_text(
        "name: p\ntransforms:\n  - dbt: dbt_project\n", encoding="utf-8"
    )
    (tmp_path / "dbt_project").mkdir()

    def fake_run_dbt(path: Path) -> None:
        pass

    monkeypatch.setattr("arsenal.cli._run_dbt", fake_run_dbt)

    code, payload = status(tmp_path)
    assert code == 0, payload
    assert payload["transforms"] == [
        {
            "transform": "dbt_project",
            "dbt": str(tmp_path / "dbt_project"),
            "status": "never-run",
            "last_success_at": None,
            "last_success_source": None,
            "last_failure_at": None,
            "error": None,
            "alert": False,
        }
    ]

    assert runner.invoke(app, ["run", "--project", str(tmp_path)]).exit_code == 0
    code, payload = status(tmp_path)
    entry = payload["transforms"][0]
    assert entry["status"] == "ok" and entry["last_success_source"] == "arsenal-run"


def test_unreadable_journal_is_a_clean_error(tmp_path: Path) -> None:
    project = transform_project(tmp_path)
    (tmp_path / ".arsenal").mkdir()
    (tmp_path / ".arsenal" / "transform_runs.json").write_text("{not json", encoding="utf-8")

    result = runner.invoke(app, ["status", "--project", str(project)])

    assert result.exit_code == 1
    assert "transform_runs.json" in result.output and "Traceback" not in result.output


# --- pipelines: unchanged without a limit, freshness with one ------------------------

PIPELINE_KEYS = {
    "pipeline",
    "spec",
    "status",
    "units",
    "rejected_rows",
    "last_completed_at",
    "alert",
}


def pipeline_project(tmp_path: Path) -> Path:
    from arsenal_core.state import StateStore
    from arsenal_core.state.store import UnitSpec

    (tmp_path / "collect.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "orders",
                "source": {"type": "file", "path": "./raw/*.csv", "format": "csv"},
                "sink": {"type": "parquet", "path": "./data/raw"},
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "arsenal.yaml").write_text(
        "name: lakehouse\npipelines: [collect.yaml]\n", encoding="utf-8"
    )
    store = StateStore(tmp_path / ".arsenal" / "orders.db")
    unit = UnitSpec.create(pipeline="orders", source="file", unit_key="a.csv", payload={})
    store.register(unit)
    store.mark_running(unit.unit_id)
    store.mark_done(unit.unit_id, row_count=1, byte_count=1, duration_ms=1)
    store.close()
    return tmp_path


def test_pipeline_entries_are_unchanged_without_a_limit(tmp_path: Path) -> None:
    code, payload = status(pipeline_project(tmp_path))

    assert code == 0, payload
    assert set(payload) == {"project", "pipelines", "streams", "transforms", "distributed", "alert"}
    assert set(payload["pipelines"][0]) == PIPELINE_KEYS
    assert payload["transforms"] == []


def test_pipeline_freshness_follows_the_same_limit(tmp_path: Path) -> None:
    project = pipeline_project(tmp_path)

    code, payload = status(project, "--max-age-seconds", "3600")
    assert code == 0, payload
    assert payload["pipelines"][0]["freshness"]["status"] == "fresh"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "arsenal.transforms.utc_now", lambda: transforms.parse_time("2099-01-01T00:00:00")
        )
        code, payload = status(project, "--max-age-seconds", "3600")
    assert code == 1
    pipeline = payload["pipelines"][0]
    assert pipeline["status"] == "stale" and pipeline["alert"] is True
