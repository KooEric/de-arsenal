"""Pilum CLI: plan, run, status, replay, reset."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import typer

from arsenal_core.errors import ArsenalError
from arsenal_core.security import Sensitivity, preview_value
from arsenal_core.version import version_callback
from pilum import __version__
from pilum.ledger import Ledger, RunLock, ledger_path
from pilum.loader import load_dispatch
from pilum.runner import dispatch_status, review_plan, run_dispatch
from pilum.sensitive import sensitive_message

# Exit codes shared by every DE Arsenal CLI: 0 ok, 1 the check found a problem, 2 the
# command could not run (bad spec, missing file, unreachable source).
EXIT_FAILURES = 1
EXIT_TOOL_ERROR = 2

app = typer.Typer(help="Pilum (experimental) — send changed records to HTTP endpoints and Slack.")


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=version_callback("de-pilum", __version__),
        is_eager=True,
        help="Print the version and exit.",
    ),
) -> None:
    del version


_SAMPLE = 3


def _fail(error: Exception) -> typer.Exit:
    typer.echo(f"error: {error}", err=True)
    return typer.Exit(EXIT_TOOL_ERROR)


def _shown_key(key: dict[str, Any], labels: Mapping[str, Sensitivity]) -> dict[str, Any]:
    """A sample key as `plan` prints it: plain values as they are, others through
    ``preview_value`` (a sensitive key column shows ``***``; PII in text is masked)."""
    return {
        name: value
        if labels.get(name, Sensitivity.SENSITIVE) is Sensitivity.PLAIN
        else preview_value(value, labels.get(name, Sensitivity.SENSITIVE))
        for name, value in key.items()
    }


@app.command(name="plan")
def plan_cmd(spec_path: Path) -> None:
    """Show what `run` would send. Sends nothing and writes nothing.

    Sensitive columns that `run` would refuse to send are printed as a warning.
    """

    try:
        spec = load_dispatch(spec_path)
        review = review_plan(spec)
    except ArsenalError as error:
        raise _fail(error) from error
    plan, blocked = review.plan, review.blocked
    samples: dict[str, list[Any]] = {}
    for action in plan.actions:
        bucket = samples.setdefault(action.kind, [])
        if len(bucket) < _SAMPLE:
            bucket.append(_shown_key(json.loads(action.record_key), review.key_sensitivity))
    payload = {
        "dispatch": spec.name,
        "mode": spec.mode,
        "first_dispatch": plan.first_dispatch,
        **plan.summary(),
        "sample_keys": samples,
    }
    typer.echo(json.dumps(payload, sort_keys=True))
    if blocked:
        # Same finding `run` refuses on; shown here so it can be fixed beforehand.
        typer.echo(f"warning: {sensitive_message(spec, blocked)}", err=True)


@app.command(name="run")
def run_cmd(
    spec_path: Path,
    confirm_initial_load: bool = typer.Option(
        False,
        "--confirm-initial-load",
        help="Allow a first run larger than safety.max_first_dispatch.",
    ),
    confirm_deletes: bool = typer.Option(
        False,
        "--confirm-deletes",
        help="Allow a mirror run to delete more than safety.max_delete_fraction of the ledger.",
    ),
) -> None:
    """Send new, changed and (mirror) removed records. Exits 1 if any were not delivered."""

    try:
        report = run_dispatch(
            load_dispatch(spec_path),
            confirm_initial_load=confirm_initial_load,
            confirm_deletes=confirm_deletes,
        )
    except ArsenalError as error:
        raise _fail(error) from error
    typer.echo(json.dumps(report.to_dict(), sort_keys=True))
    if not report.ok:
        if report.aborted:
            typer.echo(f"error: {report.aborted}", err=True)
            raise typer.Exit(EXIT_TOOL_ERROR)
        raise typer.Exit(EXIT_FAILURES)


@app.command(name="status")
def status_cmd(spec_path: Path) -> None:
    """Ledger size, last run and dead letters as JSON. Exits 1 when something needs attention."""

    try:
        payload = dispatch_status(load_dispatch(spec_path))
    except ArsenalError as error:
        raise _fail(error) from error
    typer.echo(json.dumps(payload, sort_keys=True))
    if payload["alert"]:
        raise typer.Exit(EXIT_FAILURES)


@app.command(name="replay")
def replay_cmd(
    spec_path: Path,
    limit: int | None = typer.Option(None, "--limit", min=1, help="Requeue at most N."),
) -> None:
    """Put dead letters back in line. The next `run` sends their current version."""

    try:
        spec = load_dispatch(spec_path)
        path = ledger_path(spec.state_dir, spec.name)
        with RunLock(path):
            ledger = Ledger(path)
            try:
                requeued = ledger.requeue(limit)
            finally:
                ledger.close()
    except ArsenalError as error:
        raise _fail(error) from error
    typer.echo(json.dumps({"dispatch": spec.name, "requeued": requeued}, sort_keys=True))


@app.command(name="reset")
def reset_cmd(
    spec_path: Path,
    confirm: bool = typer.Option(False, "--confirm", help="Apply. Without it, only describe."),
) -> None:
    """Forget everything that was sent. The next run sends every record again."""

    try:
        spec = load_dispatch(spec_path)
        path = ledger_path(spec.state_dir, spec.name)
        with RunLock(path):
            ledger = Ledger(path)
            try:
                size = ledger.size()
                if confirm:
                    ledger.reset()
            finally:
                ledger.close()
    except ArsenalError as error:
        raise _fail(error) from error
    payload = {
        "dispatch": spec.name,
        "action": "reset" if confirm else "dry-run",
        "forgotten_records": size,
        "warning": f"the next run re-sends all source records to {spec.destination.type}",
    }
    typer.echo(json.dumps(payload, sort_keys=True))
    if not confirm:
        typer.echo("dry-run: re-run with --confirm to apply", err=True)


if __name__ == "__main__":  # pragma: no cover
    app()
