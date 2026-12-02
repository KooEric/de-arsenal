import json
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import pytest
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from vigil.cli import app
from vigil.events import EVENT_COLUMNS, load_events
from vigil.rule import load_rules
from vigil.testing import check_rules
from vigil.unpack import CLAWSCAN_RULES_DIR, unpack_clawscan

runner = CliRunner()


def _event(**overrides: Any) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": "e1",
        "action": "secret.read",
        "decision": "deny",
        "target": "/Users/x/.ssh/id_ed25519",
        "agent_id": "main",
        "session_key": "s1",
        "observed_at": "2026-12-02T01:02:03Z",
    }
    event.update(overrides)
    return event


def _without(key: str) -> str:
    return json.dumps({k: v for k, v in _event(target="sk-SECRETVALUE").items() if k != key})


def _write(path: Path, *lines: str) -> Path:
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def test_unpack_maps_columns(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()))
    out = tmp_path / "events.parquet"
    assert unpack_clawscan(src, out) == 1
    row = (
        duckdb.connect()
        .execute(f"SELECT event_id, action, outcome, resource, actor_id FROM '{out}'")
        .fetchone()
    )
    assert row == ("e1", "secret.read", "deny", "/Users/x/.ssh/id_ed25519", "main")


def test_unpack_constants_raw_and_nulls(tmp_path: Path) -> None:
    line = json.dumps(_event(run_id="r9", executable="/bin/sh", extra={"k": [1, 2]}))
    src = _write(tmp_path / "events.jsonl", line)
    out = tmp_path / "events.parquet"
    unpack_clawscan(src, out)
    row = (
        duckdb.connect()
        .execute(f"SELECT source, service, actor_type, src_ip, region, mfa_used, raw FROM '{out}'")
        .fetchone()
    )
    assert row == ("clawscan", "clawscan", "agent", None, None, None, line)


def test_output_satisfies_events_schema(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()))
    out = tmp_path / "events.parquet"
    unpack_clawscan(src, out)
    con = load_events(str(out))
    try:
        types = {str(r[0]): str(r[1]) for r in con.execute("DESCRIBE events").fetchall()}
    finally:
        con.close()
    assert types == EVENT_COLUMNS


def test_event_time_is_utc_without_zone(tmp_path: Path) -> None:
    src = _write(
        tmp_path / "events.jsonl",
        json.dumps(_event(id="a", observed_at="2026-12-02T10:02:03.5+09:00")),
        json.dumps(_event(id="b", observed_at="2026-12-02T01:02:03Z")),
    )
    out = tmp_path / "events.parquet"
    assert unpack_clawscan(src, out) == 2
    rows = duckdb.sql(f"SELECT event_id, event_time FROM '{out}' ORDER BY event_id").fetchall()
    assert rows == [
        ("a", datetime(2026, 12, 2, 1, 2, 3, 500000)),
        ("b", datetime(2026, 12, 2, 1, 2, 3)),
    ]


def test_blank_lines_are_skipped(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", "", json.dumps(_event()), "   ")
    assert unpack_clawscan(src, tmp_path / "o.parquet") == 1


def test_bad_line_reports_line_number(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", "{not json}")
    with pytest.raises(FatalError, match="line 1"):
        unpack_clawscan(src, tmp_path / "o.parquet")


@pytest.mark.parametrize(
    "line",
    [
        _without("id"),
        _without("action"),
        _without("observed_at"),
        json.dumps(_event(target="sk-SECRETVALUE", observed_at="yesterday")),
        json.dumps(_event(target="sk-SECRETVALUE", observed_at="2026-12-02T01:02:03")),
        json.dumps(_event(target="sk-SECRETVALUE", id=7)),
        json.dumps(_event(agent_id={"token": "sk-SECRETVALUE"})),
        json.dumps(_event(target="sk-SECRETVALUE", observed_at="0001-01-01T00:00:00+01:00")),
        '{"id":"e2","action":"secret.read","observed_at":"2026-12-02T01:02:03Z",'
        '"agent_id":"sk-SECRETVALUE","target":"\\ud800"}',
        '{"id":"\\udfff","action":"secret.read","observed_at":"2026-12-02T01:02:03Z",'
        '"target":"sk-SECRETVALUE"}',
        json.dumps(["sk-SECRETVALUE"]),
        '{"target": "sk-SECRETVALUE", ',
    ],
)
def test_invalid_line_names_line_but_not_content(tmp_path: Path, line: str) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()), line)
    out = tmp_path / "o.parquet"
    with pytest.raises(FatalError, match="line 2") as info:
        unpack_clawscan(src, out)
    assert "SECRETVALUE" not in str(info.value)
    assert info.value.__cause__ is None or "SECRETVALUE" not in str(info.value.__cause__)
    assert not out.exists()
    assert list(tmp_path.glob(".*.tmp")) == []


def test_missing_source_is_fatal(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="not found"):
        unpack_clawscan(tmp_path / "nope.jsonl", tmp_path / "o.parquet")


def test_directory_source_has_its_own_message(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="is a directory"):
        unpack_clawscan(tmp_path, tmp_path / "o.parquet")


def test_run_without_events_writes_an_empty_lake_file(tmp_path: Path) -> None:
    src = tmp_path / "events.jsonl"
    src.write_text("", encoding="utf-8")
    out = tmp_path / "events.parquet"
    assert unpack_clawscan(src, out) == 0
    con = load_events(str(out))
    try:
        assert con.execute("SELECT count(*) FROM events").fetchone() == (0,)
    finally:
        con.close()


def test_write_failure_is_fatal_and_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()))
    out = tmp_path / "events.parquet"

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("vigil.unpack.os.replace", boom)
    with pytest.raises(FatalError, match="cannot write .*disk full"):
        unpack_clawscan(src, out)
    assert not out.exists()
    assert list(tmp_path.glob(".*.tmp")) == []


def test_clawscan_rules_pass_vigil_test() -> None:
    rules = load_rules(CLAWSCAN_RULES_DIR)
    assert len(rules) == 3
    assert {rule.source for rule in rules} == {"clawscan"}
    assert check_rules(rules) == {rule.id: [] for rule in rules}


def test_unpack_command_clawscan_format(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()))
    out = tmp_path / "events.parquet"
    result = runner.invoke(app, ["unpack", str(src), "--out", str(out), "--format", "clawscan"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"events": 1, "out": str(out)}
    bad = _write(tmp_path / "bad.jsonl", "{oops")
    result = runner.invoke(app, ["unpack", str(bad), "--out", str(out), "--format", "clawscan"])
    assert result.exit_code == 2
    assert "line 1" in result.output


def test_unpack_command_warns_when_out_is_not_parquet(tmp_path: Path) -> None:
    src = _write(tmp_path / "events.jsonl", json.dumps(_event()))
    good = runner.invoke(
        app, ["unpack", str(src), "--out", str(tmp_path / "e.parquet"), "--format", "clawscan"]
    )
    assert "*.parquet" not in good.stderr
    out = tmp_path / "events.pq"
    result = runner.invoke(app, ["unpack", str(src), "--out", str(out), "--format", "clawscan"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"events": 1, "out": str(out)}
    assert "*.parquet" in result.stderr
