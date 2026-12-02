"""Turn raw security logs into input Vigil can read.

CloudTrail: `unpack_cloudtrail` writes JSONL that Pugio's file source can read. CloudTrail
delivers `{"Records": [event, ...]}` files, usually gzipped. Each event becomes
one line `{"raw": "<the event as a JSON string>"}`: one string column, so events with
different nested shapes still load with a fixed schema. Field extraction happens later in SQL.

clawscan: `unpack_clawscan` maps each GuardEvent line straight onto the `events` columns and
writes Parquet that `vigil run` reads as is.
"""

from __future__ import annotations

import gzip
import json
import os
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from arsenal_core.errors import FatalError

# Trails with log file validation also write digest files here; they have no `Records`.
DIGEST_DIR = "CloudTrail-Digest"


def unpack_cloudtrail(src_dir: Path, out_file: Path) -> int:
    if not src_dir.is_dir():
        raise FatalError(f"source directory not found: {src_dir}")
    files = sorted(
        file
        for file in [*src_dir.rglob("*.json"), *src_dir.rglob("*.json.gz")]
        if DIGEST_DIR not in file.relative_to(src_dir).parts
    )
    if not files:
        raise FatalError(f"no CloudTrail files (*.json, *.json.gz) under {src_dir}")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    temp = out_file.with_name(f".{out_file.name}.tmp")
    count = 0
    try:
        with temp.open("w", encoding="utf-8") as handle:
            for file in files:
                for record in _records(file):
                    raw = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                    handle.write(json.dumps({"raw": raw}, ensure_ascii=False) + "\n")
                    count += 1
        os.replace(temp, out_file)
    except FatalError:
        temp.unlink(missing_ok=True)
        raise
    except OSError as e:
        temp.unlink(missing_ok=True)
        raise FatalError(f"cannot write {out_file}: {e}") from e
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return count


def _records(file: Path) -> list[Any]:
    opener = gzip.open if file.suffix == ".gz" else open
    try:
        with opener(file, "rt", encoding="utf-8") as handle:
            document: Any = json.load(handle)
    except (OSError, ValueError, EOFError, zlib.error) as e:
        raise FatalError(f"cannot read {file}: {e}") from e
    records: Any = document.get("Records") if isinstance(document, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if not isinstance(records, list):
        raise FatalError(f'{file}: not a CloudTrail log file (no "Records" array)')
    return records  # pyright: ignore[reportUnknownVariableType]


# Starter rules for clawscan events, shipped inside the package.
CLAWSCAN_RULES_DIR: Final = Path(__file__).parent / "reference" / "clawscan-rules"

_CLAWSCAN_SCHEMA: Final = pa.schema(
    [
        ("event_id", pa.string()),
        ("event_time", pa.timestamp("us")),
        ("source", pa.string()),
        ("service", pa.string()),
        ("action", pa.string()),
        ("actor_type", pa.string()),
        ("actor_id", pa.string()),
        ("src_ip", pa.string()),
        ("region", pa.string()),
        ("outcome", pa.string()),
        ("mfa_used", pa.bool_()),
        ("resource", pa.string()),
        ("raw", pa.string()),
    ]
)


def unpack_clawscan(src_file: Path, out_file: Path) -> int:
    """Turn a clawscan `events.jsonl` (one GuardEvent per line) into an events Parquet file.

    Blank lines are skipped. Error messages name the line number only: a GuardEvent can hold
    a secret (a command line, a file path), so line content never reaches an error message.
    """
    if src_file.is_dir():
        raise FatalError(f"{src_file} is a directory; --format clawscan reads one events.jsonl")
    if not src_file.is_file():
        raise FatalError(f"source file not found: {src_file}")
    try:
        text = src_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise FatalError(f"cannot read {src_file}: {type(e).__name__}") from None
    rows = [
        _guard_event(src_file, number, line.strip())
        for number, line in enumerate(text.splitlines(), start=1)
        if line.strip()
    ]
    table = pa.Table.from_pylist(rows, schema=_CLAWSCAN_SCHEMA)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    temp = out_file.with_name(f".{out_file.name}.tmp")
    try:
        pq.write_table(table, temp)  # pyright: ignore[reportUnknownMemberType]
        os.replace(temp, out_file)
    except OSError as e:
        raise FatalError(f"cannot write {out_file}: {e}") from e
    finally:
        temp.unlink(missing_ok=True)
    return len(rows)


def _guard_event(src_file: Path, number: int, line: str) -> dict[str, Any]:
    where = f"{src_file}: line {number}"
    try:
        event: Any = json.loads(line)
    except ValueError:
        raise FatalError(f"{where}: not valid JSON") from None
    if not isinstance(event, dict):
        raise FatalError(f"{where}: not a JSON object")
    fields: dict[str, Any] = event  # pyright: ignore[reportUnknownVariableType]
    return {
        "event_id": _required_text(where, fields, "id"),
        "event_time": _utc(where, _required_text(where, fields, "observed_at")),
        "source": "clawscan",
        "service": "clawscan",
        "action": _required_text(where, fields, "action"),
        "actor_type": "agent",
        "actor_id": _optional_text(where, fields, "agent_id"),
        "outcome": _optional_text(where, fields, "decision"),
        "resource": _optional_text(where, fields, "target"),
        "raw": line,
    }


def _utc(where: str, value: str) -> datetime:
    """`observed_at` as UTC wall time without a zone (the `events.event_time` type)."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise FatalError(f"{where}: 'observed_at' is not an ISO 8601 timestamp") from None
    if moment.tzinfo is None:
        raise FatalError(f"{where}: 'observed_at' has no time zone offset")
    try:
        return moment.astimezone(UTC).replace(tzinfo=None)
    except OverflowError:
        raise FatalError(f"{where}: 'observed_at' is out of range in UTC") from None


def _required_text(where: str, fields: dict[str, Any], name: str) -> str:
    value = _optional_text(where, fields, name)
    if not value:
        raise FatalError(f"{where}: {name!r} is missing or empty")
    return value


def _optional_text(where: str, fields: dict[str, Any], name: str) -> str | None:
    """A string field, checked here so Arrow never meets a lone surrogate (`"\\ud800"`)."""
    value = fields.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise FatalError(f"{where}: {name!r} is not a string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise FatalError(f"{where}: {name!r} is not valid Unicode (lone surrogate)") from None
    return value
