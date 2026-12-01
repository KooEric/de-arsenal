"""`<tool> --version` exits 0 and prints `<distribution> <version>` for every Typer CLI."""

import importlib
from importlib.metadata import version

import pytest
from typer.testing import CliRunner

runner = CliRunner()

CLIS = [
    ("arsenal", "de-arsenal"),
    ("pugio", "pugio"),
    ("gladius", "de-gladius"),
    ("augur", "de-augur"),
    ("aquila", "de-aquila"),
    ("ballista", "de-ballista"),
    ("censor", "de-censor"),
    ("hasta", "de-hasta"),
    ("onager", "de-onager"),
    ("pilum", "de-pilum"),
    ("vigil", "de-vigil"),
]


@pytest.mark.parametrize(("module", "distribution"), CLIS)
def test_version_option_prints_distribution_and_version(module: str, distribution: str) -> None:
    app = importlib.import_module(f"{module}.cli").app

    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[0] == f"{distribution} {version(distribution)}"


def test_arsenal_version_lists_installed_sibling_tools() -> None:
    from arsenal.cli import app

    lines = runner.invoke(app, ["--version"]).output.splitlines()

    assert f"  pugio {version('pugio')}" in lines[1:]
    assert f"  de-gladius {version('de-gladius')}" in lines[1:]


def test_version_option_short_circuits_subcommands() -> None:
    from pugio.cli import app

    result = runner.invoke(app, ["--version", "run", "missing.yaml"])

    assert result.exit_code == 0
    assert result.output == f"pugio {version('pugio')}\n"
