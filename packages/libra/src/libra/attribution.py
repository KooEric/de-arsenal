"""Point each data difference at the code line that likely caused it, using an arche run.

arche (https://github.com/Meerkatia/arche) writes ``columns.json`` (column lineage with source
lines) and ``changes.json`` (columns added, removed or redefined between two commits). Libra
reads them as plain JSON; arche itself is not imported or required.

Every link here is a candidate drawn from static analysis of the SQL, never proof: the report
labels it "likely".
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from arsenal_core.errors import FatalError
from libra.compare import Report

USAGE_KINDS = ("join_key", "filter", "group_key")
# Which row-level effect each kind of usage change most often explains.
EFFECTS = {
    "dup_keys": ("join_key", "group_key"),
    "only_before": ("filter", "join_key"),
    "only_after": ("filter", "join_key"),
    # Aggregates over a different set of rows change in value, not only in count.
    "changed_rows": ("filter", "join_key"),
}
# Effects listed only when a base snapshot shows what changed; without one every filter
# and join in the file would be named.
NEEDS_BASE = ("changed_rows",)
EXPRESSION_CHARS = 160
USAGE_LABEL = {"join_key": "JOIN key", "filter": "filter", "group_key": "GROUP BY key"}


@dataclass(frozen=True)
class Cause:
    path: str
    line: int | None
    change: str
    detail: str

    def where(self) -> str:
        return f"{self.path}:{self.line}" if self.line is not None else self.path


@dataclass(frozen=True)
class Snapshot:
    columns: list[dict[str, Any]]
    edges: list[dict[str, Any]]


def _read(path: Path) -> dict[str, Any]:
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FatalError(f"cannot read arche output {path}: {e}") from e
    if not isinstance(body, dict):
        raise FatalError(f"arche output {path} is not a JSON object")
    return body  # pyright: ignore[reportUnknownVariableType]


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []  # pyright: ignore[reportUnknownVariableType]


def load_snapshot(folder: Path) -> Snapshot:
    body = _read(folder / "columns.json")
    return Snapshot(_dicts(body.get("columns")), _dicts(body.get("edges")))


def load_seeds(folder: Path) -> list[dict[str, Any]]:
    impact = _read(folder / "changes.json").get("column_impact")
    return _dicts(impact.get("seeds")) if isinstance(impact, dict) else []  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]


def _evidence(edge: dict[str, Any]) -> tuple[str | None, int | None]:
    evidence = edge.get("evidence")
    if not isinstance(evidence, dict):
        return None, None
    path, line = evidence.get("path"), evidence.get("line")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return (
        path if isinstance(path, str) else None,
        line if isinstance(line, int) else None,
    )


def _name(column_id: str) -> str:
    return column_id.rsplit(".", 1)[-1].lower()


def _matches(path: str | None, sql_path: Path | None) -> bool:
    """True when arche's repo-relative ``path`` is the SQL file libra compared."""
    if path is None:
        return False
    if sql_path is None:
        return True
    return sql_path.resolve().as_posix().endswith("/" + path.lstrip("./"))


def _defined(snapshot: Snapshot | None, column_id: str) -> tuple[int | None, str]:
    """Line where a column is defined, and the expression that defines it."""
    if snapshot is None:
        return None, ""
    line: int | None = None
    for column in snapshot.columns:
        defined = column.get("defined")
        if column.get("id") == column_id and isinstance(defined, dict):
            value = defined.get("line")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            line = value if isinstance(value, int) else None
    for edge in snapshot.edges:
        expression = edge.get("expression")
        if edge.get("to") == column_id and isinstance(expression, str):
            return line if line is not None else _evidence(edge)[1], expression
    return line, ""


def column_causes(
    seeds: list[dict[str, Any]],
    head: Snapshot | None,
    base: Snapshot | None,
    sql_path: Path | None,
) -> dict[str, list[Cause]]:
    """Output column name (lower case) -> where arche saw it added, removed or redefined."""
    found: dict[str, list[Cause]] = {}
    for seed in seeds:
        column, change, path = seed.get("column"), seed.get("change"), seed.get("path")
        if not (isinstance(column, str) and isinstance(change, str) and isinstance(path, str)):
            continue
        if not _matches(path, sql_path):
            continue
        line, expression = _defined(base if change == "removed" else head, column)
        found.setdefault(_name(column), []).append(Cause(path, line, change, expression))
    return found


def _conditions(expression: str, column: str) -> str:
    """The parts of a condition (split on top-level AND) that read ``column``.

    arche records the whole WHERE or ON condition on every column it reads, so comparing the
    whole text would flag every column when one part changes.
    """
    name = column.rsplit(".", 1)[-1].lower()
    try:
        tree = sqlglot.parse_one(expression)
    except SqlglotError:
        return expression
    parts = list(tree.flatten()) if isinstance(tree, exp.And) else [tree]
    mine = [p.sql() for p in parts if any(c.name.lower() == name for c in p.find_all(exp.Column))]
    return " AND ".join(mine) if mine else expression


def _usages(
    snapshot: Snapshot | None, sql_path: Path | None
) -> dict[tuple[str, str], tuple[Cause, str]]:
    """(kind, column) -> (cause, the condition text that reads the column)."""
    result: dict[tuple[str, str], tuple[Cause, str]] = {}
    if snapshot is None:
        return result
    for edge in snapshot.edges:
        kind, source = edge.get("kind"), edge.get("from")
        path, line = _evidence(edge)
        if not (isinstance(kind, str) and kind in USAGE_KINDS and isinstance(source, str)):
            continue
        if path is not None and _matches(path, sql_path):
            detail = f"{USAGE_LABEL[kind]} {source.removeprefix('col:')}"
            expression = edge.get("expression")
            condition = _conditions(expression, source) if isinstance(expression, str) else ""
            result[(kind, source)] = (Cause(path, line, "", detail), condition)
    return result


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXPRESSION_CHARS else text[: EXPRESSION_CHARS - 3] + "..."


def usage_changes(
    head: Snapshot | None, base: Snapshot | None, sql_path: Path | None
) -> list[tuple[str, Cause]]:
    """(kind, cause) for JOIN keys, filters and GROUP BY keys added, removed or changed.

    A usage is changed when the same column is still used the same way but the condition
    around it reads differently (``status IN ('a')`` -> ``status IN ('a', 'b')``); that
    needs arche's ``expression`` on the edges. Without a base snapshot every usage in the
    file is a candidate, marked ``present``.
    """
    now, before = _usages(head, sql_path), _usages(base, sql_path)
    if base is None:
        return _grouped([(k[0], _with(c, "present")) for k, (c, _) in sorted(now.items())])
    added = [(k[0], _with(c, "added")) for k, (c, _) in sorted(now.items()) if k not in before]
    removed = [(k[0], _with(c, "removed")) for k, (c, _) in sorted(before.items()) if k not in now]
    changed: list[tuple[str, Cause]] = []
    for k, (cause, condition) in sorted(now.items()):
        old = before.get(k)
        if old is not None and old[1] and condition and old[1] != condition:
            detail = f"{cause.detail}: {_short(old[1])} -> {_short(condition)}"
            changed.append((k[0], Cause(cause.path, cause.line, "changed", detail)))
    return _grouped(added + removed) + changed


def _grouped(items: list[tuple[str, Cause]]) -> list[tuple[str, Cause]]:
    """One cause per kind, line and change: both sides of a JOIN condition read as one."""
    merged: dict[tuple[str, str, int | None, str], Cause] = {}
    for kind, cause in items:
        slot = (kind, cause.path, cause.line, cause.change)
        old = merged.get(slot)
        if old is None:
            merged[slot] = cause
        else:
            extra = cause.detail.removeprefix(f"{USAGE_LABEL[kind]} ")
            merged[slot] = Cause(cause.path, cause.line, cause.change, f"{old.detail}, {extra}")
    return [(slot[0], cause) for slot, cause in merged.items()]


def _with(cause: Cause, change: str) -> Cause:
    return Cause(cause.path, cause.line, change, cause.detail)


def attribute(
    report: Report,
    arche: Path,
    arche_base: Path | None,
    sql_path: Path | None,
) -> dict[str, Any]:
    """The ``likely_causes`` block: per column and per row-level effect."""
    head = load_snapshot(arche)
    base = load_snapshot(arche_base) if arche_base is not None else None
    by_column = column_causes(load_seeds(arche), head, base, sql_path)
    usages = usage_changes(head, base, sql_path)
    metrics = report.metrics()
    rows: dict[str, list[Cause]] = {}
    for effect, kinds in EFFECTS.items():
        if base is None and effect in NEEDS_BASE:
            continue
        grew = metrics.get(effect, 0) > metrics.get(f"{effect}_before", 0)
        if grew:
            rows[effect] = [c for kind, c in usages if kind in kinds]
    names = {name.lower(): name for name in _report_columns(report)}
    return {
        "note": "candidates from static analysis of the SQL (arche), not proof",
        "base_snapshot": arche_base is not None,
        "columns": {
            names.get(key, key): [asdict(c) for c in causes] for key, causes in by_column.items()
        },
        "rows": {effect: [asdict(c) for c in causes] for effect, causes in rows.items() if causes},
    }


def _report_columns(report: Report) -> list[str]:
    return [*report.before.columns, *report.after.columns]


def cause_text(cause: dict[str, Any]) -> str:
    where = f"{cause['path']}:{cause['line']}" if cause.get("line") else cause["path"]
    detail = f": {cause['detail']}" if cause.get("detail") else ""
    return f"likely {where} ({cause['change']}{detail})"
