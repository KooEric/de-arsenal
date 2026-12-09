"""Preview and publish a folder-backed dataset with one atomic DuckDB transaction."""

import glob
import hashlib
import json
import shlex
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import typer

from arsenal.dataset_postgres import parse_target, publish
from arsenal.guide import complete_paths, hint
from arsenal_core.errors import FatalError
from gladius.compile.ident import quote_ident

# Exit codes shared by every DE Arsenal CLI: 0 ok, 1 the check found a problem, 2 the
# command could not run (bad spec, missing file, unreachable source).
EXIT_FAILURES = 1
EXIT_TOOL_ERROR = 2

app = typer.Typer(help="Review what new files change in a dataset, then publish it.")
STORE = Path(".arsenal/dataset.duckdb")
EXCEL_SUFFIXES = frozenset({".xlsx", ".xlsm", ".xlsb", ".xls"})
# Excel keeps `~$name.xlsx` beside a workbook while someone has it open. It is not data.
OFFICE_LOCK_PREFIX = "~$"


@dataclass
class Rules:
    files: str
    distinct: bool = False
    key: str | None = None
    time_column: str | None = None
    measure: str | None = None
    max_age_hours: float | None = None
    postgres_table: str | None = None
    postgres_dsn_env: str | None = None
    postgres_source: str | None = None


def _rules_dict(rules: Rules) -> dict[str, Any]:
    """The rules as reported and hashed. An unset postgres_source is left out, so
    versions computed before the option existed still match."""
    values = asdict(rules)
    if values["postgres_source"] is None:
        del values["postgres_source"]
    return values


def fingerprints(pattern: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for name in sorted(glob.glob(pattern, recursive=True)):
        path = Path(name)
        if path.name.startswith(OFFICE_LOCK_PREFIX) and path.suffix.lower() in EXCEL_SUFFIXES:
            continue
        if path.is_file():
            with path.open("rb") as stream:
                result[path.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    if not result:
        raise FatalError(
            f"no input file matches {pattern}. Check that the file arrived and the path is right"
        )
    return result


def metadata(db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    if not db.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name='runs'").fetchall()[0][
        0
    ]:
        return {}
    return json.loads(
        db.execute("SELECT report FROM runs ORDER BY id DESC LIMIT 1").fetchall()[0][0]
    )


def column_types(db: duckdb.DuckDBPyConnection, table: str) -> dict[str, str]:
    return {row[0]: row[1] for row in db.execute(f"DESCRIBE {table}").fetchall()}


def align(db: duckdb.DuckDBPyConnection, left: str, right: str) -> bool:
    """Give two temporary tables the same column types where one side holds no values.

    A reader that types a column from its values (JSON) gives a column that is NULL in
    every row a placeholder type. Such a column takes the other side's type, preferring
    ``left``. A column with values on both sides and different types is a real schema
    change: nothing is done for it and the result is False.
    """
    a, b = column_types(db, left), column_types(db, right)
    if a.keys() != b.keys():
        return False
    for name in a:
        if a[name] == b[name]:
            continue
        col = quote_ident(name)
        if not db.execute(f"SELECT count({col}) FROM {right}").fetchall()[0][0]:
            db.execute(f"ALTER TABLE {right} ALTER {col} TYPE {a[name]}")
        elif not db.execute(f"SELECT count({col}) FROM {left}").fetchall()[0][0]:
            db.execute(f"ALTER TABLE {left} ALTER {col} TYPE {b[name]}")
        else:
            return False
    return True


def load_excel(db: duckdb.DuckDBPyConnection, path: str, table: str) -> None:
    """Read a workbook's first sheet as text into ``table``, as CSV is read."""
    try:
        import fastexcel  # pyright: ignore[reportMissingImports]
    except ImportError as e:
        raise FatalError(
            'reading Excel files needs the excel extra: uv tool install "de-arsenal[excel]"'
        ) from e
    try:
        sheet = fastexcel.read_excel(path).load_sheet(0, dtypes="string")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        batch = sheet.to_arrow()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    except Exception as e:  # fastexcel raises its own error types per failure
        raise FatalError(f"cannot read the Excel file {path}: {e}") from e
    db.register("excel_sheet", batch)
    try:
        db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM excel_sheet")
    finally:
        db.unregister("excel_sheet")


def load_input(db: duckdb.DuckDBPyConnection, path: str, reader: str | None, table: str) -> None:
    if reader is None:
        load_excel(db, path, table)
    else:
        db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM {reader}", [path])


def input_reader(paths: list[str]) -> str | None:
    """The DuckDB reader for one snapshot's files, or None for Excel workbooks."""
    suffixes = {Path(p).suffix.lower() for p in paths}
    if suffixes == {".csv"}:
        return "read_csv(?, header=true, all_varchar=true)"
    if suffixes <= {".jsonl", ".ndjson"}:
        return "read_json_auto(?, format='newline_delimited')"
    if suffixes == {".parquet"}:
        return "read_parquet(?)"
    if suffixes <= EXCEL_SUFFIXES:
        return None
    raise FatalError(
        "all files of one dataset must have the same format: CSV, JSONL, Parquet or Excel"
    )


def read_inputs(db: duckdb.DuckDBPyConnection, paths: list[str]) -> None:
    reader = input_reader(paths)
    # Read individually: a reordered header must never shift values into another column.
    for index, path in enumerate(paths):
        if index == 0:
            load_input(db, path, reader, "raw")
            continue
        load_input(db, path, reader, "part")
        if not align(db, "raw", "part"):
            raise FatalError(f"{path} has different columns or types from the other files")
        db.execute("INSERT INTO raw BY NAME SELECT * FROM part")
        db.execute("DROP TABLE part")


def profile(db: duckdb.DuckDBPyConnection, table: str, rules: Rules) -> dict[str, Any]:
    fields = ["count(*) AS rows"]
    if rules.measure:
        col = quote_ident(rules.measure)
        fields.extend(
            [f"sum(CAST({col} AS DOUBLE)) AS total", f"count(*) - count({col}) AS missing_measure"]
        )
    if rules.time_column:
        col = quote_ident(rules.time_column)
        fields.extend(
            [
                f"count(*) - count({col}) AS missing_time",
                f"min(CAST({col} AS TIMESTAMPTZ))::VARCHAR AS first",
                f"max(CAST({col} AS TIMESTAMPTZ))::VARCHAR AS last",
            ]
        )
    cursor = db.execute(f"SELECT {', '.join(fields)} FROM {table}")
    return dict(zip([d[0] for d in cursor.description], cursor.fetchall()[0], strict=True))


def diff(db: duckdb.DuckDBPyConnection, query: str) -> dict[str, Any]:
    count = db.execute(f"SELECT count(*) FROM ({query})").fetchall()[0][0]
    examples = db.execute(
        f"SELECT to_json(struct_pack(*COLUMNS(*))) FROM ({query}) sample LIMIT 3"
    ).fetchall()
    return {"count": count, "examples": [json.loads(row[0]) for row in examples]}


def compare(
    db: duckdb.DuckDBPyConnection, rules: Rules, previous: dict[str, Any]
) -> dict[str, Any]:
    if not previous:
        db.execute("CREATE TEMP TABLE published AS FROM candidate LIMIT 0")
    base = "published"
    if column_types(db, "published") != column_types(db, "candidate"):
        # Compare against a copy: the published table is read-only during a preview.
        db.execute("CREATE TEMP TABLE baseline AS FROM published")
        if not align(db, "baseline", "candidate"):
            raise FatalError("the input has different columns or types from the published result")
        base = "baseline"
    schema = db.execute(f"DESCRIBE {base}").fetchall()
    columns = ", ".join(quote_ident(row[0]) for row in schema)
    if not rules.key:
        return {
            label: diff(db, f"SELECT {columns} FROM {a} EXCEPT ALL SELECT {columns} FROM {b}")
            for label, a, b in (
                ("added", "candidate", base),
                ("removed", base, "candidate"),
            )
        }
    key = quote_ident(rules.key)
    for label, table in (("candidate", "candidate"), ("published", base)):
        null_keys, repeated_keys = db.execute(
            f"SELECT count(*) FILTER (WHERE k IS NULL), count(k) FROM ("
            f"SELECT {key} AS k FROM {table} GROUP BY {key} HAVING {key} IS NULL OR count(*) > 1)"
        ).fetchall()[0]
        if null_keys:
            message = f"key {rules.key} is empty ({label})"
            if repeated_keys:
                message += f"; non-empty keys that repeat: {repeated_keys}"
            raise FatalError(message)
        if repeated_keys:
            noun = "key" if repeated_keys == 1 else "keys"
            message = f"{repeated_keys} repeated {noun} for {rules.key} ({label})"
            sample = db.execute(
                f"WITH variants AS (SELECT DISTINCT * FROM {table}), "
                f"conflict AS (SELECT {key} FROM variants GROUP BY {key} "
                f"HAVING count(*) > 1 ORDER BY {key} LIMIT 1) "
                f"SELECT variants.* FROM variants SEMI JOIN conflict USING ({key}) "
                "ORDER BY ALL LIMIT 2"
            )
            rows = sample.fetchall()
            if not rows:
                hint = "; --distinct keeps one of each" if label == "candidate" else ""
                raise FatalError(f"{message}: every repeat is an identical row{hint}")
            names = [column[0] for column in sample.description]
            first, second = (dict(zip(names, row, strict=True)) for row in rows)
            raise FatalError(f"{message}: conflicting rows {first!r} and {second!r}")
    return {
        "added": diff(db, f"FROM candidate ANTI JOIN {base} USING ({key})"),
        "removed": diff(db, f"FROM {base} ANTI JOIN candidate USING ({key})"),
        "updated": diff(
            db,
            "SELECT struct_pack(*COLUMNS(p.*)) AS before, struct_pack(*COLUMNS(c.*)) AS after "
            f"FROM {base} p JOIN candidate c "
            f"USING ({key}) WHERE "
            + " OR ".join(
                f"p.{quote_ident(r[0])} IS DISTINCT FROM c.{quote_ident(r[0])}" for r in schema
            ),
        ),
    }


def assess(db: duckdb.DuckDBPyConnection, rules: Rules, previous: dict[str, Any]) -> dict[str, Any]:
    files = fingerprints(rules.files)
    old = previous.get("fingerprints", {})
    read_inputs(db, list(files))
    if files != fingerprints(rules.files):
        raise FatalError("the input changed while it was being read. Run again")
    db.execute(
        "CREATE TEMP TABLE candidate AS SELECT "
        + ("DISTINCT " if rules.distinct else "")
        + "* FROM raw"
    )
    result = profile(db, "candidate", rules)
    prior = previous.get("result", {})
    delta = {"rows": result["rows"] - prior.get("rows", 0)}
    if (
        rules.measure
        and previous.get("rules", {}).get("measure") == rules.measure
        and prior.get("total") is not None
        and result["total"] is not None
    ):
        delta["total"] = result["total"] - prior["total"]
    return {
        "rules": _rules_dict(rules),
        "fingerprints": files,
        "files": {
            path: (
                "removed"
                if path not in files
                else "new"
                if path not in old
                else "unchanged"
                if files[path] == old[path]
                else "revised"
            )
            for path in sorted(files.keys() | old.keys())
        },
        "source": profile(db, "raw", rules),
        "result": result,
        "change_since_publication": delta,
        "previous_result": previous.get("result"),
        "excluded": diff(db, "FROM raw EXCEPT ALL FROM candidate"),
        "changes": compare(db, rules, previous),
    }


def execute(
    apply: bool,
    files: str | None,
    distinct: bool | None,
    key: str | None,
    time_column: str | None,
    measure: str | None,
    max_age_hours: float | None,
    expect: str | None = None,
    postgres_table: str | None = None,
    postgres_dsn_env: str | None = None,
    postgres_source: str | None = None,
) -> dict[str, Any]:
    if apply:
        STORE.parent.mkdir(parents=True, exist_ok=True)
    target = str(STORE) if apply or STORE.exists() else ":memory:"
    with duckdb.connect(target, read_only=not apply and STORE.exists()) as db:
        db.execute("SET TimeZone='UTC'")
        db.execute("BEGIN")
        try:
            previous = metadata(db)
            values = dict(previous.get("rules", {}))
            # The two ways to reach Postgres replace each other in the saved rules.
            if postgres_source is not None:
                values.pop("postgres_dsn_env", None)
            if postgres_dsn_env is not None:
                values.pop("postgres_source", None)
            values.update(
                {
                    k: v
                    for k, v in dict(
                        files=files,
                        distinct=distinct,
                        key=key,
                        time_column=time_column,
                        measure=measure,
                        max_age_hours=max_age_hours,
                        postgres_table=postgres_table,
                        postgres_dsn_env=postgres_dsn_env,
                        postgres_source=postgres_source,
                    ).items()
                    if v is not None
                }
            )
            if not values.get("files"):
                raise FatalError("the first run needs the input, for example --files 'input/*.csv'")
            rules = Rules(**values)
            target = parse_target(
                rules.postgres_table, rules.postgres_dsn_env, rules.postgres_source
            )
            report = assess(db, rules, previous)
            if target is not None:
                report["publish"] = {"postgres": target.name}
            token_inputs = [previous.get("version"), report["rules"], report["fingerprints"]]
            report["version"] = hashlib.sha256(
                json.dumps(token_inputs, sort_keys=True).encode()
            ).hexdigest()
            if expect is not None and report["version"] != expect:
                raise FatalError(
                    "the input or the published version changed after the preview. Preview again"
                )
            if apply:
                now = datetime.now(UTC).isoformat()
                report["last_success"] = now
                report["last_input_change"] = (
                    previous.get("last_input_change")
                    if previous.get("fingerprints") == report["fingerprints"]
                    else now
                )
                if not previous:
                    db.execute("DROP TABLE published")  # empty temporary comparison baseline
                db.execute("CREATE OR REPLACE TABLE published AS FROM candidate")
                if target is not None:
                    # Postgres commits first. If it fails, the DuckDB publication rolls back
                    # too, so both keep the previous snapshot.
                    report["published_to"] = {"postgres": publish(db, "published", target)}
                db.execute("CREATE TABLE IF NOT EXISTS runs (id BIGINT, report VARCHAR)")
                db.execute(
                    "INSERT INTO runs SELECT coalesce(max(id),0)+1, ? FROM runs",
                    [json.dumps(report, default=str)],
                )
                db.execute(
                    "CREATE TABLE IF NOT EXISTS failure (message VARCHAR, failed_at TIMESTAMPTZ)"
                )
                db.execute("DELETE FROM failure")
            db.execute("COMMIT")
            return report
        except Exception as exc:
            db.execute("ROLLBACK")
            if apply:
                db.execute("BEGIN")
                db.execute(
                    "CREATE OR REPLACE TABLE failure AS SELECT ? AS message, now() AS failed_at",
                    [str(exc)],
                )
                db.execute("COMMIT")
            raise


def status_report(path: Path = STORE) -> dict[str, Any]:
    if not path.exists():
        return {"state": "never_run", "recovery": "arsenal dataset preview --files 'input/*.csv'"}
    with duckdb.connect(str(path), read_only=True) as db:
        last = metadata(db)
        failure = None
        if db.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name='failure'").fetchall()[
            0
        ][0]:
            failure = db.execute("SELECT message, failed_at::VARCHAR FROM failure").fetchone()
    limit = last.get("rules", {}).get("max_age_hours")
    stale = limit is not None and datetime.now(UTC) - datetime.fromisoformat(
        last["last_input_change"]
    ) > timedelta(hours=limit)
    return {
        "state": "failed"
        if failure
        else "stale"
        if stale
        else "published"
        if last
        else "never_run",
        "last_success": last.get("last_success"),
        "last_input_change": last.get("last_input_change"),
        "result": last.get("result"),
        "rules": last.get("rules"),
        "error": failure[0] if failure else None,
        "failed_at": failure[1] if failure else None,
        "recovery": "check the input, then arsenal dataset preview and arsenal dataset apply"
        if failure or stale
        else None,
    }


def emit(report: dict[str, Any]) -> None:
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2, default=str))


def handle(apply: bool, **opts: Any) -> None:
    try:
        report = execute(apply, **opts)
    except (FatalError, OSError, duckdb.Error) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from exc
    emit(report)
    if apply:
        hint("published. `arsenal dataset status` shows it later.")
    else:
        hint(f"nothing is published yet. If this looks right: `{apply_command(report)}`")


def apply_command(report: dict[str, Any]) -> str:
    """The `arsenal dataset apply` that publishes exactly what this preview showed."""
    parts = ["arsenal dataset apply"]
    for name, value in report.get("rules", {}).items():
        flag = "--" + name.replace("_", "-")
        if value is True:
            parts.append(flag)
        elif value not in (None, False):
            parts.append(f"{flag} {shlex.quote(str(value))}")
    parts.append(f"--expect {report['version']}")
    return " ".join(parts)


@app.command()
def preview(
    files: str | None = typer.Option(
        None, help="Input files, e.g. 'input/*.csv'.", autocompletion=complete_paths
    ),
    distinct: bool | None = None,
    key: str | None = None,
    time_column: str | None = None,
    measure: str | None = None,
    max_age_hours: float | None = typer.Option(None, min=0),
    postgres_table: str | None = typer.Option(
        None, help="Postgres table to publish to as well (schema.table)."
    ),
    postgres_dsn_env: str | None = typer.Option(
        None, help="Name of the environment variable holding the Postgres DSN."
    ),
    postgres_source: str | None = typer.Option(
        None, help="A fons source (kind postgres) to publish to, instead of --postgres-dsn-env."
    ),
) -> None:
    """Show the input, the result to publish and the change since the last publication."""
    handle(
        False,
        files=files,
        distinct=distinct,
        key=key,
        time_column=time_column,
        measure=measure,
        max_age_hours=max_age_hours,
        postgres_table=postgres_table,
        postgres_dsn_env=postgres_dsn_env,
        postgres_source=postgres_source,
    )


@app.command()
def apply(
    files: str | None = typer.Option(
        None, help="Input files, e.g. 'input/*.csv'.", autocompletion=complete_paths
    ),
    distinct: bool | None = None,
    key: str | None = None,
    time_column: str | None = None,
    measure: str | None = None,
    max_age_hours: float | None = typer.Option(None, min=0),
    expect: str | None = None,
    postgres_table: str | None = typer.Option(
        None, help="Postgres table to publish to as well (schema.table)."
    ),
    postgres_dsn_env: str | None = typer.Option(
        None, help="Name of the environment variable holding the Postgres DSN."
    ),
    postgres_source: str | None = typer.Option(
        None, help="A fons source (kind postgres) to publish to, instead of --postgres-dsn-env."
    ),
) -> None:
    """Publish the current files. --expect refuses anything but the previewed version."""
    handle(
        True,
        files=files,
        distinct=distinct,
        key=key,
        time_column=time_column,
        measure=measure,
        max_age_hours=max_age_hours,
        expect=expect,
        postgres_table=postgres_table,
        postgres_dsn_env=postgres_dsn_env,
        postgres_source=postgres_source,
    )


@app.command()
def status() -> None:
    """Show the last success, the period the data covers, stale input and how to recover."""
    try:
        report = status_report()
    except duckdb.Error as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from exc
    emit(report)
    if report["state"] != "published":
        raise typer.Exit(EXIT_FAILURES)
