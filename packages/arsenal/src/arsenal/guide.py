"""In-context help for people at a terminal: next-step hints, suggestions and `arsenal guide`.

Hints are extra lines on stderr, so stdout (JSON, CSV, tables) and the exit codes stay the
same for scripts and agents. They show when stderr is a terminal. ARSENAL_HINTS=1 turns them
on anywhere, ARSENAL_HINTS=0 turns them off.
"""

import difflib
import glob
import os
import sys
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

import typer

from arsenal_core.errors import ArsenalError

HINTS_ENV = "ARSENAL_HINTS"
MANIFEST = "arsenal.yaml"
COMPLETION_TIP = "Tab completion: run `arsenal --install-completion` once, then open a new shell."


def hints_enabled() -> bool:
    setting = os.environ.get(HINTS_ENV, "").strip().lower()
    if setting in ("1", "true", "yes", "on"):
        return True
    if setting in ("0", "false", "no", "off"):
        return False
    try:
        return sys.stderr.isatty()
    except (AttributeError, ValueError):  # replaced or closed stderr
        return False


def hint(*lines: str) -> None:
    """Print `hint: ...` lines on stderr when hints are on."""
    if not hints_enabled():
        return
    for line in lines:
        typer.echo(f"hint: {line}", err=True)


def did_you_mean(word: str, choices: Iterable[str]) -> str | None:
    matches = difflib.get_close_matches(word, list(choices), n=1, cutoff=0.6)
    return matches[0] if matches else None


def quote(path: str) -> str:
    return f"'{path}'"


def parquet_glob(output: str) -> str:
    """`./data/clean` -> `./data/clean/*.parquet`, which `peek` and `query` both read."""
    if output.endswith(".parquet") or any(ch in output for ch in "*?["):
        return output
    return output.rstrip("/") + "/*.parquet"


def missing_manifest_hint(proj_dir: Path) -> None:
    if (proj_dir / MANIFEST).exists():
        return
    hint(
        f"there is no {MANIFEST} in {proj_dir}.",
        "start a project with `arsenal init --list`, or point at one with --project <dir>.",
        "`arsenal guide` shows where you are and what to run next.",
    )


# ---------------------------------------------------------------- shell completion


RECIPES_DIRNAME = "recipes"


def available_recipes() -> list[str]:
    root = resources.files("arsenal") / RECIPES_DIRNAME
    return sorted(p.name for p in root.iterdir() if p.is_dir() and p.name != "__pycache__")


def complete_recipes(incomplete: str) -> list[str]:
    return [name for name in available_recipes() if name.startswith(incomplete)]


def complete_paths(incomplete: str) -> list[str]:
    """File and folder names for SOURCE-like arguments (shells get no file fallback there)."""
    matches = sorted(glob.glob(glob.escape(incomplete) + "*"))
    return [m + os.sep if os.path.isdir(m) else m for m in matches[:200]]


# ---------------------------------------------------------------- arsenal guide


def outputs(proj: Any) -> list[str]:
    """Parquet globs the project writes: transform outputs first, then parquet sinks."""
    from arsenal.project import DbtProjectRef
    from arsenal_core.spec import load_pipeline
    from gladius.loader import load_transform

    found: list[str] = []
    for ref in proj.transforms:
        if isinstance(ref, DbtProjectRef):
            continue
        try:
            output = load_transform(ref).output
        except ArsenalError:
            continue
        if "://" not in output:
            found.append(parquet_glob(output))
    for path in proj.pipelines:
        try:
            sink = load_pipeline(path).sink
        except ArsenalError:
            continue
        sink_path = getattr(sink, "path", None)
        if sink.type == "parquet" and isinstance(sink_path, str) and "://" not in sink_path:
            found.append(parquet_glob(sink_path))
    return found


def look_at_data_steps(globs: list[str]) -> list[str]:
    if not globs:
        return ['arsenal query "SELECT ..."     # SQL over your Parquet files']
    first = quote(globs[0])
    return [
        f"arsenal peek {first}",
        f'arsenal query "SELECT count(*) FROM {first}"',
    ]


def _project_state(proj_dir: Path, proj: Any) -> tuple[str, list[str]]:
    """('never-run' | 'ok' | 'attention', names needing attention)."""
    from arsenal import stages, transforms

    entries: list[dict[str, Any]] = []
    entries += [stages.pipeline_status(path) for path in proj.pipelines]
    journal = transforms.read_journal(proj_dir)
    entries += [transforms.transform_status(proj_dir, ref, journal) for ref in proj.transforms]
    attention = [str(e.get("pipeline") or e.get("transform")) for e in entries if e.get("alert")]
    if attention:
        return "attention", attention
    if entries and all(e.get("status") == "never-run" for e in entries):
        return "never-run", []
    return "ok", []


def guide_lines(proj_dir: Path) -> list[str]:
    """What this folder is and the commands to run next, as plain lines for stdout."""
    from arsenal import dataset
    from arsenal.project import load_project

    manifest = proj_dir / MANIFEST
    store = proj_dir / dataset.STORE
    lines: list[str] = []

    if not manifest.exists() and not store.exists():
        recipes = ", ".join(available_recipes())
        lines += [
            f"No {MANIFEST} here ({proj_dir}). Pick a way to start:",
            "",
            "  Build a pipeline from a recipe:",
            "    arsenal init --list",
            "    arsenal init csv-cleanup",
            f"    (recipes: {recipes})",
            "",
            "  Review a folder of CSV/Excel files, then publish it:",
            "    arsenal dataset preview --files 'input/*.csv'",
            "",
            "  Take a first look at one file:",
            "    arsenal peek <file>",
        ]
    elif not manifest.exists():
        report = dataset.status_report(store)
        state = report.get("state")
        lines.append(f"Dataset in {proj_dir}: {state}.")
        if state == "published":
            lines += [
                "",
                "  When new files arrive, review and publish again:",
                "    arsenal dataset preview",
                "    arsenal dataset apply --expect <version from preview>",
            ]
        else:
            lines += [
                "",
                "  Next:",
                "    arsenal dataset status    # what went wrong and how to recover",
                "    arsenal dataset preview",
                "    arsenal dataset apply --expect <version>",
            ]
    else:
        try:
            proj = load_project(manifest)
        except ArsenalError as e:
            return [
                f"{MANIFEST} has a problem: {e}",
                "",
                "  Fix it, then:",
                "    arsenal check",
                "",
                COMPLETION_TIP,
            ]
        try:
            state, attention = _project_state(proj_dir, proj)
        except ArsenalError as e:
            state, attention = "error", [str(e)]
        lines.append(f"Project {proj.name!r} in {proj_dir}.")
        if state == "never-run":
            lines += [
                "Not run yet.",
                "",
                "  Next:",
                "    arsenal check     # validate the specs, runs nothing",
                "    arsenal run",
            ]
        elif state == "attention":
            lines += [
                "Needs attention: " + ", ".join(attention),
                "",
                "  Next:",
                "    arsenal status    # details, as JSON",
                "    arsenal run       # resumes where it stopped",
            ]
        elif state == "error":
            lines += [
                f"A spec has a problem: {attention[0]}",
                "",
                "  Next:",
                "    arsenal check",
            ]
        else:
            lines += [
                "Last run succeeded.",
                "",
                "  Look at the data:",
                *(f"    {step}" for step in look_at_data_steps(outputs(proj))),
                "",
                "  Later:",
                "    arsenal run       # picks up new input, skips what is done",
                "    arsenal status    # freshness and alerts, as JSON",
            ]
    lines += ["", COMPLETION_TIP]
    return lines
