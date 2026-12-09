"""Read the old and new SQL, and refuse anything that is not one read-only query."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from arsenal_core.errors import FatalError

JINJA_MARKERS = ("{{", "{%")


@dataclass(frozen=True)
class SqlPair:
    """The two versions of one query, plus where each came from."""

    before: str
    after: str
    before_label: str
    after_label: str


def read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise FatalError(f"cannot read {path}: {e.strerror or e}") from e


def read_git(path: Path, ref: str) -> str:
    """The file's content at ``ref``, resolved relative to the file's own folder."""
    folder = path.resolve().parent
    try:
        result = subprocess.run(
            ["git", "show", f"{ref}:./{path.name}"],
            cwd=folder,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as e:
        raise FatalError(f"cannot run git: {e.strerror or e}") from e
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()[-1:] or ["unknown error"]
        raise FatalError(f"git show {ref}:{path.name} failed: {detail[0]}")
    return result.stdout


def load_pair(
    path: Path | None, before: Path | None, after: Path | None, git_ref: str | None
) -> SqlPair:
    if git_ref is not None:
        if path is None or before is not None or after is not None:
            raise FatalError("--git takes one SQL file and no --before/--after")
        return SqlPair(read_git(path, git_ref), read_file(path), f"{git_ref}:{path}", str(path))
    if before is None or after is None or path is not None:
        raise FatalError("give --before and --after, or one SQL file with --git REF")
    return SqlPair(read_file(before), read_file(after), str(before), str(after))


def clean(sql: str, label: str, dialect: str) -> str:
    """Return ``sql`` without a trailing semicolon, after checking it is one SELECT-like query.

    A query's text is passed to the warehouse unchanged: parsing only decides whether to run
    it. A model file that wraps one query (``CREATE TABLE x AS SELECT ...``, ``INSERT INTO x
    SELECT ...``) gives back that query, so the table is never written.
    """
    if any(marker in sql for marker in JINJA_MARKERS):
        raise FatalError(
            f"{label} contains template tags; compile it first (for dbt: dbt compile) "
            "and pass the compiled SQL"
        )
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except ParseError as e:
        raise FatalError(f"{label} could not be parsed as {dialect} SQL: {e}") from e
    if len(statements) != 1:
        raise FatalError(f"{label} must hold exactly one statement, found {len(statements)}")
    statement = statements[0]
    if isinstance(statement, exp.Query):
        return sql.strip().rstrip(";").strip()
    inner = _model_query(statement)
    if inner is None:
        raise FatalError(
            f"{label} must be a query (SELECT, WITH or UNION) or a model that builds a table "
            "from one (CREATE TABLE/VIEW ... AS, INSERT INTO ... SELECT), not a command"
        )
    # A model file: compare the query it would write; the table itself is never created.
    return inner.sql(dialect=dialect)


def _model_query(statement: object) -> exp.Query | None:
    """The SELECT inside ``CREATE TABLE|VIEW ... AS SELECT`` or ``INSERT INTO ... SELECT``."""
    if isinstance(statement, exp.Create) and statement.kind not in ("TABLE", "VIEW"):
        return None
    if not isinstance(statement, exp.Create | exp.Insert):
        return None
    inner: object = statement.args.get("expression")
    return inner if isinstance(inner, exp.Query) else None
