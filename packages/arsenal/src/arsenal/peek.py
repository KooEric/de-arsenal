"""`arsenal peek` — a first look at a table that keeps sensitive values off the screen (G4).

Classification follows Augur's catalog: per column, the most frequent values, distinct
count, non-null rows and the rarest value's count, all over the first
``SAMPLE_ROW_LIMIT`` rows (``ColumnProfile`` requires the same rows for all three).
NULL share and the min/max of ``plain`` columns are read over the whole table in one
aggregate pass, so a date range or a sparse column is not judged from the first rows.

A source is a path or glob DuckDB can read (``'./data/clean/*.parquet'``, CSV, JSON),
or ``<file>.duckdb:<table>`` for a table in a DuckDB database (opened read-only).
"""

from __future__ import annotations

import re
import typing as t
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath

import duckdb

from arsenal_core.errors import FatalError
from arsenal_core.security import (
    MASK,
    ColumnProfile,
    Overrides,
    Sensitivity,
    classify,
    mask_pii,
    mask_secrets,
    preview_value,
    printable,
)
from arsenal_core.security.sensitivity import is_plain_dtype, sample_text

SAMPLE_ROW_LIMIT: t.Final = 10_000
CLASSIFY_SAMPLE_VALUES: t.Final = 100
MAX_CELL_CHARS: t.Final = 40
MAX_LINE_CHARS: t.Final = 120

_GLOB_CHARS: t.Final = frozenset("*?[{")
_DUCKDB_TABLE: t.Final = re.compile(r"^(?P<db>.+\.duckdb):(?P<table>[^:/\\]+)$", re.IGNORECASE)
_QUOTED: t.Final = re.compile(r"'(?:[^']|'')*'?|\"(?:[^\"]|\"\")*\"?")
_ALIAS: t.Final = "peek_src"


@dataclass(frozen=True, slots=True)
class PeekColumn:
    name: str
    dtype: str
    sensitivity: Sensitivity
    null_ratio: float
    minimum: str | None
    maximum: str | None


@dataclass(frozen=True, slots=True)
class PeekReport:
    dataset: str
    columns: tuple[PeekColumn, ...]
    rows: tuple[tuple[str, ...], ...]
    row_count: int = 0


def default_dataset(source: str) -> str:
    """The override dataset name: the last fixed directory before the first glob part,
    else the file's stem (``./data/clean/*.parquet`` → ``clean``, ``orders.parquet`` →
    ``orders``, ``x.duckdb:published`` → ``published``)."""
    found = _DUCKDB_TABLE.match(source)
    if found:
        return found["table"]
    parts = PurePath(source).parts
    for index, part in enumerate(parts):
        if not _GLOB_CHARS.isdisjoint(part):
            fixed = [p for p in parts[:index] if p not in (".", "..", "/")]
            return fixed[-1] if fixed else Path.cwd().name
    return PurePath(source).stem


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _quote_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _relation(con: duckdb.DuckDBPyConnection, source: str) -> str:
    """The SQL relation for ``source``; attaches a DuckDB database read-only."""
    found = _DUCKDB_TABLE.match(source)
    if found is None:
        return _quote_literal(source)
    con.execute(f"ATTACH {_quote_literal(found['db'])} AS {_ALIAS} (READ_ONLY)")
    table = ".".join(_quote_ident(part) for part in found["table"].split("."))
    return f"{_ALIAS}.{table}"


def _profile(con: duckdb.DuckDBPyConnection, rel: str, name: str, dtype: str) -> ColumnProfile:
    """Augur's ``_column_stats`` over the first SAMPLE_ROW_LIMIT rows, NULLs excluded."""
    if is_plain_dtype(dtype):
        return ColumnProfile(name=name, dtype=dtype)
    sql = (
        f"WITH base AS (SELECT {_quote_ident(name)} AS raw FROM {rel} LIMIT {SAMPLE_ROW_LIMIT}),"
        " grouped AS (SELECT raw, count(*) AS n FROM base WHERE raw IS NOT NULL GROUP BY raw)"
        " SELECT CAST(raw AS VARCHAR) AS v, count(*) OVER () AS d,"
        " sum(n) OVER () AS non_null, min(n) OVER () AS least"
        f" FROM grouped ORDER BY n DESC, v LIMIT {CLASSIFY_SAMPLE_VALUES}"
    )
    rows = t.cast(list[tuple[t.Any, int, int, int]], con.execute(sql).fetchall())
    if not rows:
        return ColumnProfile(name=name, dtype=dtype, distinct_count=0)
    _, distinct, non_null, least = rows[0]
    return ColumnProfile(
        name=name,
        dtype=dtype,
        samples=tuple(r[0] for r in rows),
        distinct_count=int(distinct),
        row_count=int(non_null),
        min_value_count=int(least),
    )


def _summary(
    con: duckdb.DuckDBPyConnection, rel: str, classified: Sequence[tuple[str, str, Sensitivity]]
) -> tuple[int, tuple[PeekColumn, ...]]:
    """Total rows, and each column's NULL share and (``plain`` only) min/max, in one pass."""
    exprs = ["count(*)"]
    for name, _, sensitivity in classified:
        col = _quote_ident(name)
        exprs.append(f"count({col})")
        if sensitivity is Sensitivity.PLAIN:
            exprs += [f"CAST(min({col}) AS VARCHAR)", f"CAST(max({col}) AS VARCHAR)"]
    row = t.cast(tuple[t.Any, ...], con.execute(f"SELECT {', '.join(exprs)} FROM {rel}").fetchone())
    total, values = int(row[0]), iter(row[1:])
    columns: list[PeekColumn] = []
    for name, dtype, sensitivity in classified:
        non_null = int(next(values))
        low = high = None
        if sensitivity is Sensitivity.PLAIN:
            low, high = next(values), next(values)
        columns.append(
            PeekColumn(
                name=name,
                dtype=dtype,
                sensitivity=sensitivity,
                null_ratio=(total - non_null) / total if total else 0.0,
                minimum=None if low is None else preview_value(low, sensitivity),
                maximum=None if high is None else preview_value(high, sensitivity),
            )
        )
    return total, tuple(columns)


def _cell(value: object, sensitivity: Sensitivity, show_sensitive: bool) -> str:
    if not show_sensitive:
        return preview_value(value, sensitivity)
    text = sample_text(value)
    return "" if text is None else printable(text)


def _safe_error(exc: Exception, source: str) -> str:
    """DuckDB's first line with every quoted span masked except the source path (and,
    for ``<file>.duckdb:<table>``, the database path), then secrets and PII masked."""
    line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    found = _DUCKDB_TABLE.match(source)
    paths = (source, found["db"]) if found else (source,)
    keep = {quoted for p in paths for quoted in (f"'{p}'", f'"{p}"', _quote_literal(p))}
    return mask_pii(mask_secrets(_QUOTED.sub(lambda m: m[0] if m[0] in keep else MASK, line)))


def peek_source(
    source: str,
    *,
    rows: int = 5,
    dataset: str | None = None,
    show_sensitive: bool = False,
    overrides: Overrides,
) -> PeekReport:
    """Schema, NULL share, ``plain`` min/max and ``rows`` sample rows of ``source``.

    Cells go through ``preview_value`` unless ``show_sensitive``; min/max only for
    ``plain`` columns. DuckDB errors become FatalError with quoted values masked."""
    name = dataset or default_dataset(source)
    con = duckdb.connect()
    try:
        rel = _relation(con, source)
        desc = con.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()
        classified = [
            (
                str(r[0]),
                str(r[1]),
                classify(
                    _profile(con, rel, str(r[0]), str(r[1])),
                    override=overrides.lookup(name, str(r[0])),
                ),
            )
            for r in desc
        ]
        total, columns = _summary(con, rel, classified)
        raw = con.execute(f"SELECT * FROM {rel} LIMIT {max(rows, 0)}").fetchall()
    except duckdb.Error as exc:
        message = f"peek failed for {name}: {_safe_error(exc, source)}"
        raise FatalError(mask_pii(mask_secrets(message))) from None
    finally:
        con.close()
    shown = tuple(
        tuple(_cell(v, c.sensitivity, show_sensitive) for v, c in zip(r, columns, strict=True))
        for r in raw
    )
    return PeekReport(dataset=name, columns=columns, rows=shown, row_count=total)


def _clip(text: str, width: int = MAX_CELL_CHARS) -> str:
    text = printable(text)
    return text if len(text) <= width else text[: width - 1] + "…"


def _table(header: Sequence[str], body: Sequence[Sequence[str]]) -> list[str]:
    cells = [[_clip(c) for c in header], *([_clip(c) for c in r] for r in body)]
    widths = [max(len(r[i]) for r in cells) for i in range(len(header))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip() for r in cells]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return lines


def _records(header: Sequence[str], body: Sequence[Sequence[str]]) -> list[str]:
    names = [_clip(h, 30) for h in header]
    width = max((len(n) for n in names), default=0)
    lines: list[str] = []
    for index, row in enumerate(body, 1):
        lines.append(f"-- row {index}")
        lines += [
            f"{n.ljust(width)}  {_clip(v, MAX_LINE_CHARS - width - 2)}"
            for n, v in zip(names, row, strict=True)
        ]
    return lines


def render_report(report: PeekReport) -> str:
    """The report as text no wider than MAX_LINE_CHARS (rows switch to one record each)."""
    schema = [
        (
            c.name,
            c.dtype,
            c.sensitivity.value,
            f"{c.null_ratio:.1%}",
            c.minimum or "",
            c.maximum or "",
        )
        for c in report.columns
    ]
    lines = [f"{_clip(report.dataset)}: {report.row_count} rows, {len(report.columns)} columns", ""]
    lines += _table(("column", "type", "class", "null%", "min", "max"), schema)
    lines += ["", f"sample rows ({len(report.rows)}):"]
    header = [c.name for c in report.columns]
    rows = _table(header, report.rows)
    fits = all(len(line) <= MAX_LINE_CHARS for line in rows)
    lines += rows if fits else _records(header, report.rows)
    return "\n".join(lines)
