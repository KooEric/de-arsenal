"""Gladius CLI (M3 Task 3.6).

compile: 생성될 SQL을 그대로 출력 — 투명성 커맨드, 마법 없음.
run: 변환 실행.
query: 수집·변환 결과 Parquet에 즉석 SQL — 미니 DWH의 "아하 모먼트".
"""

import json
import sys
from pathlib import Path

import pyarrow.csv as pa_csv
import typer

from arsenal_core.errors import ArsenalError
from arsenal_core.version import version_callback
from gladius import __version__
from gladius.compile import compile_sql
from gladius.engine import query as run_query
from gladius.engine import run_transform
from gladius.engine import show as show_table
from gladius.loader import load_transform

# Exit codes shared by every DE Arsenal CLI: 0 ok, 1 the check found a problem, 2 the
# command could not run (bad spec, missing file, unreachable source).
EXIT_TOOL_ERROR = 2

app = typer.Typer(help="Gladius — YAML transforms compiled to DuckDB SQL, and ad-hoc queries.")


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=version_callback("de-gladius", __version__),
        is_eager=True,
        help="Print the version and exit.",
    ),
) -> None:
    del version


@app.command(name="compile")
def compile_cmd(spec_path: Path) -> None:
    """Print the SQL a transform spec compiles to. Runs nothing."""
    try:
        spec = load_transform(spec_path)
        sql = compile_sql(spec)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    typer.echo(sql)


@app.command(name="run")
def run_cmd(spec_path: Path) -> None:
    """Run a transform: Parquet in, DuckDB, Parquet out."""
    try:
        spec = load_transform(spec_path)
        out = run_transform(spec)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    typer.echo(f"done: {out}")


@app.command(name="query")
def query_cmd(
    sql: str,
    fmt: str = typer.Option("table", "--format", help="table | csv | jsonl"),
    limit: int = typer.Option(0, help="Maximum rows to show; 0 shows all."),
) -> None:
    """Run SQL over the ingested and transformed Parquet files."""
    effective_sql = sql if limit <= 0 else f"SELECT * FROM ({sql}) AS _gladius_query LIMIT {limit}"
    try:
        result = run_query(effective_sql)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e

    if fmt == "table":
        show_table(result)
    elif fmt == "csv":
        pa_csv.write_csv(  # pyright: ignore[reportPrivateImportUsage, reportUnknownMemberType]
            result, sys.stdout.buffer
        )
    elif fmt == "jsonl":
        for row in result.to_pylist():
            typer.echo(json.dumps(row))
    else:
        typer.echo(f"error: unsupported --format: {fmt!r} (table | csv | jsonl)", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR)


if __name__ == "__main__":
    app()
