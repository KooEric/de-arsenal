import json
from pathlib import Path

from typer.testing import CliRunner

from pugio.cli import app

runner = CliRunner()


def write_cp949_semicolon(tmp_path: Path) -> Path:
    path = tmp_path / "staff.csv"
    path.write_bytes("id;이름;code\n1;홍;007\n2;김;008\n".encode("cp949"))
    return path


def test_profile_names_encoding_delimiter_and_text_columns(tmp_path: Path) -> None:
    path = write_cp949_semicolon(tmp_path)

    result = runner.invoke(app, ["profile", str(path)])

    assert result.exit_code == 1  # a semicolon file needs --normalize first
    assert "encoding   cp949" in result.output
    assert "leading zeros: keep as string" in result.output
    assert f"pugio profile {path} --normalize" in result.output


def test_profile_normalize_writes_a_comma_csv_and_a_source_block(tmp_path: Path) -> None:
    path = write_cp949_semicolon(tmp_path)
    out = tmp_path / "input/staff.csv"
    out.parent.mkdir()

    result = runner.invoke(app, ["profile", str(path), "--normalize", str(out)])

    assert result.exit_code == 0
    assert out.read_text(encoding="utf-8").splitlines()[0] == "id,이름,code"
    assert "source:" in result.output


def test_profile_json_report(tmp_path: Path) -> None:
    path = tmp_path / "plain.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")

    result = runner.invoke(app, ["profile", str(path), "--json"])

    assert result.exit_code == 0
    assert json.loads(result.output)["delimiter"] == "comma"


def test_profile_missing_file_is_a_tool_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["profile", str(tmp_path / "nope.csv")])

    assert result.exit_code == 2
