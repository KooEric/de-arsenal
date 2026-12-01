"""Transform run records and the transform section of ``arsenal status``.

Gladius keeps no run history for a full transform, and a failed run removes its
temporary output, so nothing on disk says a transform failed. ``arsenal run``
therefore writes one small record per transform to
``.arsenal/transform_runs.json``: the last success, the last failure and its
error. A transform run by hand with ``gladius run`` has no record; its output
files' modification time stands in for the last success.

Freshness uses the limit given to ``arsenal status --max-age-seconds``, the same
flag and the same Scorpio check as ``pugio status``. There is no default limit,
because Arsenal does not know how often a project is meant to run.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pyarrow as pa
import pyarrow.parquet as pq
from scorpio import assess_freshness

from arsenal.project import DbtProjectRef
from arsenal_core.errors import FatalError
from gladius.loader import load_transform

JOURNAL = Path(".arsenal") / "transform_runs.json"

Journal = dict[str, dict[str, Any]]


def utc_now() -> datetime:
    """Current time (seam for tests)."""
    return datetime.now(UTC)


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def journal_key(project_dir: Path, ref: Path | DbtProjectRef) -> str:
    path = ref.dbt if isinstance(ref, DbtProjectRef) else ref
    try:
        return path.relative_to(project_dir).as_posix()
    except ValueError:
        return path.as_posix()


def read_journal(project_dir: Path) -> Journal:
    path = project_dir / JOURNAL
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FatalError(f"cannot read {path}: {exc} (delete it to start the record over)") from exc
    if not isinstance(raw, dict):
        raise FatalError(f"cannot read {path}: expected a JSON object")
    return {
        str(key): cast(dict[str, Any], value)
        for key, value in cast(dict[Any, Any], raw).items()
        if isinstance(value, dict)
    }


def write_journal(project_dir: Path, journal: Journal) -> None:
    path = project_dir / JOURNAL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(journal, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def record_run(project_dir: Path, ref: Path | DbtProjectRef, *, error: str | None = None) -> None:
    """Record one transform outcome. ``error=None`` means it succeeded."""
    journal = read_journal(project_dir)
    key = journal_key(project_dir, ref)
    previous = journal.get(key, {})
    now = _iso(utc_now())
    if error is None:
        entry = {**previous, "last_success_at": now, "error": None}
    else:
        entry = {**previous, "last_failure_at": now, "error": error}
    write_journal(project_dir, {**journal, key: entry})


def _output_files(output: Path) -> list[Path]:
    if output.is_file():
        return [output]
    if output.is_dir():
        return sorted(output.glob("**/*.parquet"))
    return []


def _row_count(files: list[Path]) -> int | None:
    try:
        counts: list[int] = [
            int(pq.ParquetFile(f).metadata.num_rows)  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            for f in files
        ]
        return sum(counts)
    except (OSError, pa.ArrowException):
        return None  # e.g. a file being replaced while status reads it


def _base_entry(record: dict[str, Any], output_mtime: datetime | None) -> dict[str, Any]:
    recorded = record.get("last_success_at")
    success = parse_time(recorded) if isinstance(recorded, str) else None
    source: str | None = "arsenal-run" if success is not None else None
    if output_mtime is not None and (success is None or output_mtime > success):
        success, source = output_mtime, "output-mtime"
    failed_raw = record.get("last_failure_at")
    failure = parse_time(failed_raw) if isinstance(failed_raw, str) else None
    failed = failure is not None and (success is None or failure > success)
    return {
        "last_success_at": _iso(success) if success is not None else None,
        "last_success_source": source,
        "last_failure_at": _iso(failure) if failure is not None else None,
        "error": record.get("error") if failed else None,
        "status": "failed" if failed else ("ok" if success is not None else "never-run"),
        "alert": failed,
    }


def freshness_block(last_success_at: str | None, max_age_seconds: float) -> dict[str, Any]:
    result = assess_freshness(last_success_at, max_age_seconds=max_age_seconds, now=utc_now())
    return {
        "status": result.status,
        "age_seconds": result.age_seconds,
        "limit_seconds": result.max_age_seconds,
        "alert": result.alert,
    }


def apply_freshness(
    entry: dict[str, Any], last_success_at: str | None, max_age_seconds: float | None
) -> dict[str, Any]:
    """Add a freshness block; a stale entry alerts. Without a limit the entry is unchanged."""
    if max_age_seconds is None:
        return entry
    block = freshness_block(last_success_at, max_age_seconds)
    if not block["alert"]:
        return {**entry, "freshness": block}
    status = entry["status"] if entry["alert"] else "stale"
    return {**entry, "freshness": block, "status": status, "alert": True}


def transform_status(
    project_dir: Path,
    ref: Path | DbtProjectRef,
    journal: Journal,
    max_age_seconds: float | None = None,
) -> dict[str, Any]:
    """One transform's last run, output and alert. Reads only; call from the project dir."""
    record = journal.get(journal_key(project_dir, ref), {})
    if isinstance(ref, DbtProjectRef):
        head: dict[str, Any] = {"transform": ref.dbt.name, "dbt": str(ref.dbt)}
        output_mtime = None
    else:
        spec = load_transform(ref)
        head = {"transform": spec.name, "spec": str(ref), "output": spec.output}
        files = [] if "://" in spec.output else _output_files(Path(spec.output))
        head["files"] = len(files)
        head["rows"] = _row_count(files) if files else None
        output_mtime = (
            datetime.fromtimestamp(max(f.stat().st_mtime for f in files), UTC) if files else None
        )
    entry = {**head, **_base_entry(record, output_mtime)}
    return apply_freshness(entry, entry["last_success_at"], max_age_seconds)
