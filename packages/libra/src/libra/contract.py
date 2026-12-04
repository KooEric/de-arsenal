"""Score the old and new results against a data contract, inside the warehouse.

A contract lists what the result must hold: columns, their type family, no empty values,
unique values, numeric bounds and accepted values. Each rule becomes one count of violating
rows, computed by an aggregate query, so the check returns numbers and never rows. Both
sides are scored, so the report can name the rules the change broke.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.yaml_io import yaml_error_summary
from libra.compare import AFTER, BEFORE, Builder, family, plain
from libra.engines import Column, Engine

# Same thresholds as Censor's grades (packages/censor/src/censor/grade.py), on a 0-100 score.
GRADE_THRESHOLDS = (("A+", 95.0), ("A", 90.0), ("B", 80.0), ("C", 70.0), ("D", 60.0))
LOWEST_GRADE = "F"
Family = Literal["numeric", "string", "date", "timestamp", "boolean"]


class ContractColumn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    type: Family | None = None
    nullable: bool = True
    unique: bool = False
    min: float | None = None
    max: float | None = None
    accepted: list[str | int | float] | None = Field(default=None, min_length=1)


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    columns: list[ContractColumn] = Field(min_length=1)
    allow_extra: bool = True


@dataclass(frozen=True)
class Rule:
    column: str
    rule: str
    expression: str | None  # SQL counting violating rows; None for schema rules


@dataclass(frozen=True)
class Outcome:
    column: str
    rule: str
    before: int
    after: int

    @property
    def broken(self) -> bool:
        return self.before == 0 and self.after > 0

    @property
    def fixed(self) -> bool:
        return self.before > 0 and self.after == 0


def load(path: Path) -> Contract:
    try:
        body = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise FatalError(f"cannot read contract {path}: {e.strerror or e}") from e
    except yaml.YAMLError as e:
        raise FatalError(f"contract {path}: {yaml_error_summary(e)}") from e
    try:
        return Contract.model_validate(body)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise FatalError(f"contract {path}: {where}: {first['msg']}") from e


def grade(score: float) -> str:
    for name, floor in GRADE_THRESHOLDS:
        if score >= floor:
            return name
    return LOWEST_GRADE


def _literal(value: str | int | float) -> str:
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return repr(value)


def _actual(found: Sequence[Column]) -> dict[str, Column]:
    """Contract names match result columns case-insensitively (Snowflake upper-cases them)."""
    return {c.name.lower(): c for c in found}


def rules(contract: Contract, q: Builder, found: Sequence[Column] = ()) -> list[Rule]:
    actual = _actual(found)
    out: list[Rule] = []
    for col in contract.columns:
        match = actual.get(col.name.lower())
        c = q.q(match.name if match is not None else col.name)
        out.append(Rule(col.name, "present", None))
        if col.type is not None:
            out.append(Rule(col.name, f"type {col.type}", None))
        if not col.nullable:
            out.append(Rule(col.name, "not empty", f"SUM(CASE WHEN {c} IS NULL THEN 1 ELSE 0 END)"))
        if col.unique:
            out.append(Rule(col.name, "unique", f"COUNT({c}) - COUNT(DISTINCT {c})"))
        if col.min is not None:
            check = f"CAST({c} AS DOUBLE) < {col.min!r}"
            out.append(
                Rule(col.name, f">= {col.min:g}", f"SUM(CASE WHEN {check} THEN 1 ELSE 0 END)")
            )
        if col.max is not None:
            check = f"CAST({c} AS DOUBLE) > {col.max!r}"
            out.append(
                Rule(col.name, f"<= {col.max:g}", f"SUM(CASE WHEN {check} THEN 1 ELSE 0 END)")
            )
        if col.accepted is not None:
            values = ", ".join(_literal(v) for v in col.accepted)
            check = f"{c} IS NOT NULL AND {c} NOT IN ({values})"
            out.append(
                Rule(col.name, "accepted values", f"SUM(CASE WHEN {check} THEN 1 ELSE 0 END)")
            )
    return out


def _schema_count(rule: Rule, columns: dict[str, Column]) -> int:
    column = columns.get(rule.column.lower())
    if column is None:
        return 1
    if rule.rule.startswith("type "):
        return 0 if family(column.type) == rule.rule.removeprefix("type ") else 1
    return 0


def _side(
    engine: Engine, q: Builder, table: str, found: Sequence[Column], contract: Contract
) -> list[int]:
    columns = _actual(found)
    checks = rules(contract, q, found)
    counts = [_schema_count(r, columns) for r in checks]
    runnable = [i for i, r in enumerate(checks) if r.expression and r.column.lower() in columns]
    if runnable:
        fields = ", ".join(f"{checks[i].expression} AS r{n}" for n, i in enumerate(runnable))
        rows = engine.rows(q.wrap(f"SELECT {fields} FROM {table}"))
        for i, value in zip(runnable, rows[0], strict=True):
            counts[i] = int(plain(value) or 0)
    return counts


def _extra(contract: Contract, found: Sequence[Column]) -> int:
    expected = {c.name.lower() for c in contract.columns}
    return 0 if contract.allow_extra else sum(1 for c in found if c.name.lower() not in expected)


def score(
    engine: Engine,
    q: Builder,
    contract: Contract,
    before: Sequence[Column],
    after: Sequence[Column],
) -> dict[str, Any]:
    checks = rules(contract, q)
    old = _side(engine, q, BEFORE, before, contract)
    new = _side(engine, q, AFTER, after, contract)
    outcomes = [Outcome(r.column, r.rule, b, a) for r, b, a in zip(checks, old, new, strict=True)]
    if not contract.allow_extra:
        outcomes.append(
            Outcome("*", "no extra columns", _extra(contract, before), _extra(contract, after))
        )

    def summary(side: str) -> dict[str, Any]:
        passed = sum(1 for o in outcomes if getattr(o, side) == 0)
        value = 100.0 * passed / len(outcomes)
        return {
            "passed": passed,
            "total": len(outcomes),
            "score": round(value, 1),
            "grade": grade(value),
        }

    return {
        "name": contract.name,
        "before": summary("before"),
        "after": summary("after"),
        "broken": [asdict(o) for o in outcomes if o.broken],
        "fixed": [asdict(o) for o in outcomes if o.fixed],
        "rules": [asdict(o) for o in outcomes],
    }
