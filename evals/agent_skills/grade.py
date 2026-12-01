"""Deterministic grading: rebuild the agent's project from scratch and compare with a golden query.

The grader never trusts files the agent left behind. It copies the workspace, deletes every
Parquet file and all pipeline state, then runs `arsenal check` and `arsenal run` itself. So a
pass means the project's specs reproduce the answer, not that the agent wrote the right file
once by hand.

Failure modes are judged in pipeline order, as in augur's evaluate.py (an earlier failure is
the cause of later ones):
  NO_PROJECT       no arsenal.yaml in the workspace
  CHECK_FAILED     `arsenal check` exits non-zero
  RUN_FAILED       `arsenal run` exits non-zero on a clean rebuild
  NO_OUTPUT        no Parquet under the requested output directory
  MISSING_COLUMNS  a requested column is absent
  KEY_NOT_UNIQUE   the key the person asked for repeats
  WRONG_SHAPE      row count differs from the golden query
  WRONG_RESULT     same row count, different values
  NOT_IDEMPOTENT   a second `arsenal run` changes the output
  CORRECT
"""

from __future__ import annotations

import os
import shutil
import subprocess
import typing as t
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import duckdb

from evals.agent_skills.scenario import Scenario

FAILURE_MODES = (
    "NO_PROJECT",
    "CHECK_FAILED",
    "RUN_FAILED",
    "NO_OUTPUT",
    "MISSING_COLUMNS",
    "KEY_NOT_UNIQUE",
    "WRONG_SHAPE",
    "WRONG_RESULT",
    "NOT_IDEMPOTENT",
    "CORRECT",
)
COMMAND_TIMEOUT_SECONDS = 300
STATE_GLOBS = ("**/*.parquet", "**/*.lock")
STATE_DIRS = (".arsenal",)
DETAIL_CHARS = 600

Row = tuple[t.Any, ...]


@dataclass(frozen=True)
class Grade:
    failure_mode: str
    detail: str
    expected_rows: int | None = None
    actual_rows: int | None = None

    @property
    def passed(self) -> bool:
        return self.failure_mode == "CORRECT"


def clean_copy(workspace: Path, dest: Path) -> Path:
    """Copy the project without its outputs and checkpoints, ready for a rebuild."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(workspace, dest, symlinks=True)
    for name in STATE_DIRS:
        shutil.rmtree(dest / name, ignore_errors=True)
    for pattern in STATE_GLOBS:
        for path in dest.glob(pattern):
            path.unlink()
    for writers in dest.glob("**/.*.writers"):
        shutil.rmtree(writers, ignore_errors=True)
    return dest


def _arsenal(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    try:
        return subprocess.run(
            ["arsenal", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        return subprocess.CompletedProcess(e.cmd, 124, "", f"timed out after {e.timeout}s")


def _tail(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout + proc.stderr).strip()[-DETAIL_CHARS:]


def _normalize(v: t.Any) -> t.Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, float):
        return round(v, 6)
    return v


def rows_equal(a: list[Row], b: list[Row]) -> bool:
    """Order-insensitive comparison after value normalisation (augur's rule)."""
    na = sorted((tuple(_normalize(x) for x in r) for r in a), key=repr)
    nb = sorted((tuple(_normalize(x) for x in r) for r in b), key=repr)
    return na == nb


def golden_rows(scenario: Scenario) -> list[Row]:
    sql = scenario.checks.golden_sql.format(
        input=scenario.input_dir.as_posix(), scenario=scenario.root.as_posix()
    )
    return duckdb.sql(sql).fetchall()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def check_output(scenario: Scenario, project: Path, expected: list[Row]) -> Grade:
    checks = scenario.checks
    out = project / checks.output
    if not out.is_dir() or not any(out.glob("**/*.parquet")):
        return Grade("NO_OUTPUT", f"no Parquet under {checks.output}")
    source = f"read_parquet('{out.as_posix()}/**/*.parquet', union_by_name = true)"
    con = duckdb.connect()
    columns = [r[0] for r in con.sql(f"DESCRIBE SELECT * FROM {source}").fetchall()]
    missing = [c for c in checks.columns if c not in columns]
    if missing:
        return Grade("MISSING_COLUMNS", f"missing {missing}; output has {columns}")
    key = ", ".join(_quote(k) for k in checks.key)
    total, distinct = t.cast(
        Row, con.sql(f"SELECT count(*), count(DISTINCT ({key})) FROM {source}").fetchall()[0]
    )
    if total != distinct:
        return Grade("KEY_NOT_UNIQUE", f"{total} rows, {distinct} distinct keys", None, total)
    try:
        actual = con.sql(f"SELECT {checks.compare} FROM {source}").fetchall()
    except duckdb.Error as e:
        return Grade("WRONG_RESULT", f"output does not normalise: {e}"[:DETAIL_CHARS])
    if len(actual) != len(expected):
        return Grade("WRONG_SHAPE", "row count differs", len(expected), len(actual))
    if not rows_equal(expected, actual):
        return Grade("WRONG_RESULT", "values differ", len(expected), len(actual))
    return Grade("CORRECT", "", len(expected), len(actual))


def grade(scenario: Scenario, workspace: Path, scratch: Path) -> Grade:
    if not (workspace / "arsenal.yaml").exists():
        return Grade("NO_PROJECT", "no arsenal.yaml")
    project = clean_copy(workspace, scratch)
    check = _arsenal(["check"], project)
    if check.returncode != 0:
        return Grade("CHECK_FAILED", _tail(check))
    run = _arsenal(["run"], project)
    if run.returncode != 0:
        return Grade("RUN_FAILED", _tail(run))
    expected = golden_rows(scenario)
    first = check_output(scenario, project, expected)
    if not first.passed:
        return first
    rerun = _arsenal(["run"], project)
    if rerun.returncode != 0:
        return Grade("NOT_IDEMPOTENT", "second run failed: " + _tail(rerun))
    second = check_output(scenario, project, expected)
    if not second.passed:
        return Grade("NOT_IDEMPOTENT", f"second run: {second.failure_mode} {second.detail}")
    return first
