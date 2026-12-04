"""In-context help: next-step hints on stderr, suggestions, shell completion, `arsenal guide`."""

import json
import os
from pathlib import Path

import pytest
from arsenal import guide
from arsenal.cli import app
from arsenal.dataset import apply_command
from typer.testing import CliRunner

runner = CliRunner()


@pytest.fixture
def hints_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(guide.HINTS_ENV, "1")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scaffolded csv-cleanup project as the working directory."""
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init", "csv-cleanup"])
    assert result.exit_code == 0, result.output
    return tmp_path


# ---------------------------------------------------------------- hints


def test_hints_follow_the_environment_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(guide.HINTS_ENV, "1")
    assert guide.hints_enabled()
    monkeypatch.setenv(guide.HINTS_ENV, "0")
    assert not guide.hints_enabled()


def test_hints_are_off_when_stderr_is_not_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(guide.HINTS_ENV, raising=False)
    # CliRunner's stderr is not a terminal, like a script's or an agent's.
    result = runner.invoke(app, ["run", "--project", "no-such-dir"])
    assert result.exit_code == 2
    assert "hint:" not in result.stderr


@pytest.mark.usefixtures("hints_on")
def test_run_without_a_manifest_points_to_init_and_guide(tmp_path: Path) -> None:
    result = runner.invoke(app, ["run", "--project", str(tmp_path)])
    assert result.exit_code == 2  # exit code unchanged by the hint
    assert result.stderr.startswith("error: manifest not found")
    assert "arsenal init --list" in result.stderr
    assert "arsenal guide" in result.stderr


@pytest.mark.usefixtures("hints_on")
def test_check_and_run_hint_the_next_step_on_stderr_only(project: Path) -> None:
    checked = runner.invoke(app, ["check"])
    assert checked.exit_code == 0, checked.output
    assert "hint: next: `arsenal run`" in checked.stderr
    assert "hint:" not in checked.stdout

    ran = runner.invoke(app, ["run"])
    assert ran.exit_code == 0, ran.output
    assert "arsenal peek './data/clean/*.parquet'" in ran.stderr
    assert ran.stdout.strip().endswith("done: 1 pipeline(s), 1 transform(s)")


@pytest.mark.usefixtures("hints_on")
def test_status_json_stays_parseable_with_hints_on(project: Path) -> None:
    runner.invoke(app, ["run"])
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["alert"] is False


@pytest.mark.usefixtures("hints_on")
def test_query_on_a_bare_table_name_explains_paths(tmp_path: Path) -> None:
    result = runner.invoke(app, ["query", "SELECT * FROM no_such_table"])
    assert result.exit_code == 2
    assert "FROM './data/clean/*.parquet'" in result.stderr


def test_unknown_recipe_suggests_the_closest(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "csv-cleenup", "--dest", str(tmp_path)])
    assert result.exit_code == 2
    assert "Did you mean 'csv-cleanup'?" in result.stderr


def test_init_into_the_current_folder_skips_the_cd_step(project: Path) -> None:
    del project
    result = runner.invoke(app, ["init", "csv-cleanup", "--dest", "other"])
    assert "1. cd other" in result.stdout
    assert "arsenal check" in result.stdout


@pytest.mark.usefixtures("hints_on")
def test_dataset_preview_hints_the_apply_that_publishes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "a.csv").write_text("id,v\n1,a\n1,a\n", encoding="utf-8")
    preview = runner.invoke(app, ["dataset", "preview", "--files", "input/*.csv", "--distinct"])
    assert preview.exit_code == 0, preview.output
    version = json.loads(preview.stdout)["version"]
    expected = f"arsenal dataset apply --files 'input/*.csv' --distinct --expect {version}"
    assert expected in preview.stderr

    applied = runner.invoke(app, ["dataset", "apply", "--files", "input/*.csv", "--distinct",
                                  "--expect", version])  # fmt: skip
    assert applied.exit_code == 0, applied.output
    assert "arsenal dataset status" in applied.stderr


def test_apply_command_quotes_values() -> None:
    report = {"rules": {"files": "my input/*.csv", "key": None, "distinct": False}, "version": "v"}
    assert apply_command(report) == "arsenal dataset apply --files 'my input/*.csv' --expect v"


# ---------------------------------------------------------------- completion


def test_recipe_and_format_completion() -> None:
    from arsenal.cli import complete_format

    assert guide.complete_recipes("csv") == ["csv-cleanup"]
    assert "github-issues" in guide.complete_recipes("")
    assert complete_format("j") == ["jsonl"]


def test_path_completion_marks_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "input").mkdir()
    (tmp_path / "input.csv").write_text("a\n", encoding="utf-8")
    assert sorted(guide.complete_paths("inp")) == sorted(["input.csv", "input" + os.sep])


def test_shell_completion_offers_recipe_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("_ARSENAL_COMPLETE", "complete_bash")
    monkeypatch.setenv("COMP_WORDS", "arsenal init csv")
    monkeypatch.setenv("COMP_CWORD", "2")
    result = runner.invoke(app, [], prog_name="arsenal")
    assert "csv-cleanup" in result.stdout


# ---------------------------------------------------------------- arsenal guide


def test_guide_in_an_empty_folder_shows_ways_to_start(tmp_path: Path) -> None:
    result = runner.invoke(app, ["guide", "--project", str(tmp_path)])
    assert result.exit_code == 0
    assert "arsenal init csv-cleanup" in result.stdout
    assert "arsenal dataset preview" in result.stdout
    assert "--install-completion" in result.stdout


def test_guide_follows_the_project_from_scaffold_to_run(project: Path) -> None:
    before = runner.invoke(app, ["guide"])
    assert "Not run yet." in before.stdout
    assert "arsenal check" in before.stdout

    runner.invoke(app, ["run"])
    after = runner.invoke(app, ["guide"])
    assert "Last run succeeded." in after.stdout
    assert "arsenal peek './data/clean/*.parquet'" in after.stdout


def test_guide_reports_a_broken_manifest(tmp_path: Path) -> None:
    (tmp_path / "arsenal.yaml").write_text("name: [unterminated", encoding="utf-8")
    result = runner.invoke(app, ["guide", "--project", str(tmp_path)])
    assert result.exit_code == 0
    assert "arsenal.yaml has a problem" in result.stdout


def test_guide_reports_a_failed_transform(project: Path) -> None:
    transform = project / "transform.yaml"
    transform.write_text(
        transform.read_text(encoding="utf-8").replace("dedup: [id]", "dedup: [no_such_column]"),
        encoding="utf-8",
    )
    assert runner.invoke(app, ["run"]).exit_code == 2
    result = runner.invoke(app, ["guide"])
    assert "Needs attention: clean-rows" in result.stdout
    assert "arsenal status" in result.stdout


def test_guide_reports_an_invalid_spec(project: Path) -> None:
    (project / "transform.yaml").write_text("name: x\nsteps: 3\n", encoding="utf-8")
    result = runner.invoke(app, ["guide"])
    assert "A spec has a problem" in result.stdout
    assert "arsenal check" in result.stdout
