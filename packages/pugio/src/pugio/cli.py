"""Pugio CLI. 재실행은 곧 재개다 — resume 플래그는 존재하지 않는다.

구현: docs/plans/2026-07-08-m1-core-foundation.md Task 9
M2 확장: retry, dlq list/retry 서브커맨드 (docs/02-architecture.md "CLI 설계")
"""

from pathlib import Path

import typer
from scorpio import assess_freshness

from arsenal_core.errors import ArsenalError, FatalError
from arsenal_core.spec import load_pipeline
from arsenal_core.state import StateStore
from arsenal_core.version import version_callback
from pugio import __version__
from pugio.ddl import trino_hive_external_table
from pugio.dlq import dlq_dir, read_reason, remove_dlq, split_rejected_rows
from pugio.profile_file import main as profile_main
from pugio.runner import run_pipeline
from pugio.transfer.runner import run_transfer, transfer_status
from pugio.transfer.spec import load_transfer, with_range

# Exit codes shared by every DE Arsenal CLI: 0 ok, 1 the check found a problem, 2 the
# command could not run (bad spec, missing file, unreachable source).
EXIT_FAILURES = 1
EXIT_TOOL_ERROR = 2

app = typer.Typer(
    help="Pugio — ingestion that resumes: a rerun continues where the last run stopped."
)


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=version_callback("pugio", __version__),
        is_eager=True,
        help="Print the version and exit.",
    ),
) -> None:
    del version


dlq_app = typer.Typer(help="Dead-letter queue: list and retry quarantined units.")
app.add_typer(dlq_app, name="dlq")
transfer_app = typer.Typer(
    help="query → S3 → Redshift COPY. The source engine exports; rows skip this machine."
)
app.add_typer(transfer_app, name="transfer")


@app.command()
def run(spec_path: Path) -> None:
    """Run a pipeline. An interrupted run continues where it stopped."""
    try:
        spec = load_pipeline(spec_path)
        report = run_pipeline(spec)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    typer.echo(
        f"done: fetched={report.fetched} written={report.written} "
        f"skipped={report.skipped} quarantined={report.quarantined}"
        + (f" rejected_rows={report.rejected_rows}" if report.rejected_rows else "")
    )


@app.command()
def status(
    spec_path: Path,
    cost: bool = typer.Option(
        False, "--cost", help="Also show total rows, bytes, processing time and freshness."
    ),
    max_age_seconds: float | None = typer.Option(
        None,
        "--max-age-seconds",
        min=0.001,
        help="Freshness limit in seconds; stale data prints an alert and exits 1.",
    ),
) -> None:
    """Summarize unit states. --cost adds cumulative rows, bytes and time."""
    try:
        spec = load_pipeline(spec_path)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    store = StateStore(Path(spec.state_dir) / f"{spec.name}.db")
    try:
        counts = store.counts(spec.name)
        metrics = store.pipeline_metrics(spec.name) if cost else None
        freshness = (
            assess_freshness(
                store.pipeline_metrics(spec.name).last_completed_at,
                max_age_seconds=max_age_seconds,
            )
            if max_age_seconds is not None
            else None
        )
    finally:
        store.close()
    if not counts:
        typer.echo("no runs yet")
        return
    for state, n in sorted(counts.items()):
        typer.echo(f"{state}: {n}")
    rejected = split_rejected_rows(spec.state_dir, spec.name)
    if rejected:
        typer.echo(f"rejected_rows: {rejected} (on_violation: split; see `pugio dlq list`)")
    if metrics is not None:
        typer.echo(
            f"cost: units={metrics.completed_units} rows={metrics.row_count} "
            f"bytes={metrics.byte_count} duration_ms={metrics.duration_ms} "
            f"last_completed_at={metrics.last_completed_at or 'none'}"
        )
    if freshness is not None:
        typer.echo(
            f"freshness: status={freshness.status} "
            f"age_seconds={freshness.age_seconds if freshness.age_seconds is not None else 'none'} "
            f"limit_seconds={freshness.max_age_seconds}"
        )
        if freshness.alert:
            typer.echo(f"alert: freshness {freshness.message}", err=True)
            raise typer.Exit(EXIT_FAILURES)


SkipRowsOption = typer.Option(None, "--skip-rows", help="Lines above the header (default: detect).")
NormalizeOption = typer.Option(
    None, "--normalize", help="Write a UTF-8, comma-delimited copy here."
)
JsonOption = typer.Option(False, "--json", help="Print the report as JSON only.")


@app.command()
def profile(
    file: Path,
    skip_rows: int | None = SkipRowsOption,
    normalize: Path | None = NormalizeOption,
    as_json: bool = JsonOption,
) -> None:
    """Profile a delimited text file and print a `source:` block to start the spec.

    Reports encoding, delimiter, header line, columns that must stay text, null-like
    tokens and key candidates. Exits 1 when Pugio cannot read the file as it is.
    """
    argv = [str(file)]
    if skip_rows is not None:
        argv += ["--skip-rows", str(skip_rows)]
    if normalize is not None:
        argv += ["--normalize", str(normalize)]
    if as_json:
        argv.append("--json")
    code = profile_main(argv, prog="pugio profile")
    if code:
        raise typer.Exit(code)


@app.command()
def ddl(
    spec_path: Path,
    table: str | None = typer.Option(None, "--table", help="Table name (default: pipeline name)."),
    schema: str = typer.Option("default", "--schema", help="Trino schema."),
    catalog: str = typer.Option("hive", "--catalog", help="Trino catalog (Hive connector)."),
) -> None:
    """Print CREATE TABLE for a Trino Hive external table over a Parquet sink.

    Uses the schema recorded by the pipeline's last run. Prints only; run the
    statement in Trino yourself. An external table has one fixed schema, so pin
    CSV column types (`source.column_types`) if files may disagree.
    """
    try:
        spec = load_pipeline(spec_path)
        if spec.sink.type != "parquet":
            hint = (
                " (Trino reads an iceberg sink through its catalog; no DDL is needed)"
                if spec.sink.type == "iceberg"
                else ""
            )
            raise FatalError(
                f"pugio ddl describes a parquet sink; this pipeline writes to "
                f"{spec.sink.type}{hint}"
            )
        state_file = Path(spec.state_dir) / f"{spec.name}.db"
        if not state_file.exists():
            raise FatalError(f"no recorded schema for {spec.name!r}: run the pipeline once first")
        store = StateStore(state_file)
        try:
            recorded = store.last_schema(spec.name)
        finally:
            store.close()
        if recorded is None:
            raise FatalError(f"no recorded schema for {spec.name!r}: run the pipeline once first")
        statement = trino_hive_external_table(
            schema_json=recorded,
            location=spec.sink.path,
            catalog=catalog,
            schema=schema,
            table=table or spec.name.replace("-", "_"),
        )
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    typer.echo(statement)


@dlq_app.command("list")
def dlq_list(spec_path: Path) -> None:
    """List quarantined units, one per line: unit_id, unit_key, reason.

    Pass the unit_id in the first column to `dlq retry --unit`.
    """
    try:
        spec = load_pipeline(spec_path)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    store = StateStore(Path(spec.state_dir) / f"{spec.name}.db")
    try:
        records = store.quarantined(spec.name)
    finally:
        store.close()
    # on_violation: split은 unit을 done으로 두고 걸러진 행만 DLQ에 남긴다.
    split_reasons = [
        reason
        for path in sorted(dlq_dir(spec.state_dir, spec.name).glob("*.json"))
        if (reason := read_reason(path)).get("mode") == "split"
    ]
    if not records and not split_reasons:
        typer.echo("no quarantined units")
        return
    for reason in split_reasons:
        typer.echo(
            f"{reason.get('unit_id')}  {reason.get('unit_key')}  "
            f"split: {reason.get('rejected_rows')} rows rejected {reason.get('violations')}"
        )
    for rec in records:
        json_path = dlq_dir(spec.state_dir, spec.name) / f"{rec.unit_id}.json"
        unit_key = rec.unit_id
        if json_path.exists():
            reason = read_reason(json_path)
            unit_key = str(reason.get("unit_key", rec.unit_id))
        typer.echo(f"{rec.unit_id}  {unit_key}  {rec.last_error}")


@dlq_app.command("retry")
def dlq_retry(spec_path: Path, unit: str = typer.Option(..., "--unit")) -> None:
    """Return a quarantined unit to pending and delete its DLQ file; the next run refetches it.

    --unit takes the unit_id that `dlq list` prints first. Not supported for REST cursor
    or link pagination, where a past page cannot be requested again.
    """
    # A cursor/link frontier only moves forward, so a rerun never produces the quarantined
    # page's unit again: requeueing it would orphan it. Refuse and keep the DLQ evidence.
    try:
        spec = load_pipeline(spec_path)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    if spec.source.type == "rest" and spec.source.pagination.mode in ("cursor", "link"):
        typer.echo(
            "error: dlq retry is not supported for cursor/link pagination in P0 "
            "(forward-only cursor cannot regenerate a past page)",
            err=True,
        )
        raise typer.Exit(EXIT_TOOL_ERROR)
    store = StateStore(Path(spec.state_dir) / f"{spec.name}.db")
    try:
        updated = store.requeue(unit)
    finally:
        store.close()
    if updated == 0:
        typer.echo(f"error: no quarantined unit with id {unit}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR)
    remove_dlq(spec.state_dir, spec.name, unit)
    typer.echo(f"requeued {unit}")


_START = typer.Option(
    None, "--start", help="Override split.start (inclusive), e.g. a scheduler's interval start"
)
_END = typer.Option(None, "--end", help="Override split.end (exclusive)")


@transfer_app.command("run")
def transfer_run(
    spec_path: Path,
    reexport: bool = typer.Option(
        False,
        "--reexport",
        help="Run the source query again for units whose export an earlier run saved",
    ),
    start: str | None = _START,
    end: str | None = _END,
) -> None:
    """Export each unit with the source engine, then COPY it into Redshift. Reruns resume."""
    try:
        spec = with_range(load_transfer(spec_path), start, end)
        report = run_transfer(spec, reexport=reexport)
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    typer.echo(
        f"done: loaded={report.loaded} skipped={report.skipped} rows={report.rows} "
        f"exported={report.exported} reused_exports={report.reused_exports}"
    )


@transfer_app.command("status")
def transfer_status_command(
    spec_path: Path, start: str | None = _START, end: str | None = _END
) -> None:
    """Unit counts by state, and the error of each failed unit in the range."""
    try:
        status = transfer_status(with_range(load_transfer(spec_path), start, end))
    except ArsenalError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(EXIT_TOOL_ERROR) from e
    if not status.counts:
        typer.echo("no runs yet")
        return
    for state, n in sorted(status.counts.items()):
        typer.echo(f"{state}: {n}")
    for failed in status.failed:
        typer.echo(f"failed {failed.unit_key}: {failed.error}")


if __name__ == "__main__":
    app()
