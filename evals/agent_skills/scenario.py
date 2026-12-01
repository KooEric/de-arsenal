"""Scenarios: a request in the user's words, fixture inputs, and the checks that decide pass/fail.

Each scenario lives in scenarios/<id>/ with scenario.yaml, input/ (copied into the agent's
workspace) and optionally golden/ (read only by the grader).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).resolve().parent
SCENARIOS_DIR = HERE / "scenarios"
REPO = HERE.parents[1]


class Checks(BaseModel):
    model_config = ConfigDict(frozen=True)
    output: str  # Parquet directory, relative to the project root
    columns: tuple[str, ...]  # must all be present in the output
    key: tuple[str, ...]  # must be unique in the output
    golden_sql: str  # {input} and {scenario} are replaced with absolute paths
    compare: str  # select list applied to the output to match golden_sql's columns


class Scenario(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    guide: str  # the guide whose instructions decide pass/fail
    guides: tuple[str, ...]  # guides an agent is expected to need
    prompt: str
    checks: Checks
    root: Path

    @property
    def input_dir(self) -> Path:
        return self.root / "input"


def load_scenario(path: Path) -> Scenario:
    data = yaml.safe_load((path / "scenario.yaml").read_text(encoding="utf-8"))
    scenario = Scenario.model_validate({**data, "root": path})
    if scenario.id != path.name:
        raise ValueError(f"{path}: id {scenario.id!r} does not match its directory")
    if scenario.guide not in scenario.guides:
        raise ValueError(f"{path}: guide {scenario.guide!r} is not listed in guides")
    return scenario


def load_scenarios(names: list[str] | None = None) -> list[Scenario]:
    found = {p.name: p for p in sorted(SCENARIOS_DIR.iterdir()) if (p / "scenario.yaml").exists()}
    wanted = names or list(found)
    unknown = [n for n in wanted if n not in found]
    if unknown:
        raise ValueError(f"unknown scenario(s): {', '.join(unknown)}; have {', '.join(found)}")
    return [load_scenario(found[n]) for n in wanted]


def prepare_workspace(scenario: Scenario, bundle: Path, dest: Path) -> Path:
    """A fresh project directory: the portable agent bundle plus the scenario's inputs."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(bundle, dest)
    shutil.copytree(scenario.input_dir, dest / "input")
    return dest
