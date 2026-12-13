import json
from pathlib import Path

from _warehouse import OLD, build
from typer.testing import CliRunner

from libra.cli import app

runner = CliRunner()
FAN_OUT = (
    "SELECT o.order_id, o.customer_id, o.amount, o.status FROM orders o "
    "JOIN (SELECT order_id FROM orders UNION ALL SELECT order_id FROM extra) x USING (order_id)"
)


def files(tmp_path: Path, new: str) -> list[str]:
    (tmp_path / "old.sql").write_text(OLD)
    (tmp_path / "new.sql").write_text(new)
    database = build(tmp_path / "w.duckdb")
    return [
        "diff",
        "--before",
        str(tmp_path / "old.sql"),
        "--after",
        str(tmp_path / "new.sql"),
        "--database",
        database,
    ]


def test_text_report(tmp_path: Path) -> None:
    result = runner.invoke(app, [*files(tmp_path, FAN_OUT), "--key", "order_id"])
    assert result.exit_code == 0, result.output
    assert "rows" in result.output and "100 -> 105 (+5)" in result.output
    assert "order_id duplicates" in result.output and "0 -> 5" in result.output
    assert "keys not compared" in result.output


def test_fail_on_sets_exit_code(tmp_path: Path) -> None:
    result = runner.invoke(
        app, [*files(tmp_path, FAN_OUT), "--key", "order_id", "--fail-on", "dup_keys>0"]
    )
    assert result.exit_code == 1
    assert "FAILED: dup_keys>0" in result.output


def test_json_report(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            *files(tmp_path, FAN_OUT),
            "--key",
            "order_id",
            "--format",
            "json",
            "--fail-on",
            "rows_delta>100,only_after>0",
        ],
    )
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert body["metrics"]["dup_keys"] == 5
    assert body["failed"] == []
    assert body["verified"] is True


def test_markdown_report(tmp_path: Path) -> None:
    new = "SELECT order_id, customer_id, amount + 1 AS amount, status, 1 AS flag FROM orders"
    result = runner.invoke(
        app,
        [
            *files(tmp_path, new),
            "--key",
            "order_id",
            "--format",
            "markdown",
            "--fail-on",
            "changed_rows>0",
        ],
    )
    assert result.exit_code == 1
    assert "| Measure | Change |\n|---|---|" in result.output
    assert "| rows with changed values | 100 / 100 |" in result.output
    assert "total 50,500 -> 50,600" in result.output
    assert "**Failed:** `changed_rows>0`" in result.output
    assert "column added" in result.output


def test_tool_errors_exit_2(tmp_path: Path) -> None:
    args = files(tmp_path, "DROP TABLE orders")
    assert runner.invoke(app, args).exit_code == 2
    args = files(tmp_path, OLD)
    bad = runner.invoke(app, [*args, "--fail-on", "nonsense"])
    assert bad.exit_code == 2 and "expected e.g." in bad.output
    unknown = runner.invoke(app, [*args, "--fail-on", "only_after>0"])
    assert unknown.exit_code == 2 and "available here" in unknown.output
    where = runner.invoke(app, [*args, "--where", "1 = (", "--key", "order_id"])
    assert where.exit_code == 2 and "--where" in where.output


def test_where_and_removed_columns(tmp_path: Path) -> None:
    new = "SELECT order_id, CAST(amount AS VARCHAR) AS amount FROM orders"
    result = runner.invoke(
        app, [*files(tmp_path, new), "--key", "order_id", "--where", "order_id <= 10"]
    )
    assert result.exit_code == 0, result.output
    assert "10 -> 10" in result.output
    assert "column removed" in result.output and "column retyped" in result.output
    assert "values not compared" in result.output


def test_version() -> None:
    assert "de-libra" in runner.invoke(app, ["--version"]).output


def test_markdown_report_ends_with_a_link_back_to_libra(tmp_path: Path) -> None:
    result = runner.invoke(
        app, [*files(tmp_path, FAN_OUT), "--key", "order_id", "--format", "markdown"]
    )
    assert result.exit_code == 0, result.output
    last = result.output.strip().splitlines()[-1]
    assert "[libra](https://github.com/Meerkatia/de-arsenal/tree/main/packages/libra)" in last
    assert "only aggregates left the warehouse" in last


def test_text_report_has_no_link_footer(tmp_path: Path) -> None:
    result = runner.invoke(app, [*files(tmp_path, FAN_OUT), "--key", "order_id"])
    assert result.exit_code == 0, result.output
    assert "github.com" not in result.output


def test_html_footer_links_back_to_libra(tmp_path: Path) -> None:
    page = tmp_path / "report.html"
    result = runner.invoke(app, [*files(tmp_path, FAN_OUT), "--html", str(page)])
    assert result.exit_code == 0, result.output
    footer = page.read_text(encoding="utf-8").split("<footer>")[1].split("</footer>")[0]
    assert 'href="https://github.com/Meerkatia/de-arsenal/tree/main/packages/libra"' in footer


def test_column_total_shows_its_change() -> None:
    from libra.report import _delta  # pyright: ignore[reportPrivateUsage]

    assert _delta(4352151.3, 4665494.62) == " (+313,343.32)"
    assert _delta(10, 7) == " (-3)"
    assert _delta(0.1 + 0.2, 0.3) == ""  # float noise is not a change
