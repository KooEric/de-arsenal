import json
import re
from pathlib import Path

import pytest
from _warehouse import OLD, build
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from libra.cli import app
from libra.contract import grade, load

runner = CliRunner()
NEW = (
    "SELECT o.order_id, o.customer_id, o.amount - 2000 AS amount, 'void' AS status, 1 AS flag "
    "FROM orders o JOIN (SELECT order_id FROM orders UNION ALL SELECT order_id FROM extra) x "
    "USING (order_id)"
)
CONTRACT = """
name: orders
allow_extra: false
columns:
  - {name: order_id, nullable: false, unique: true}
  - {name: amount, type: numeric, min: 0, max: 100000}
  - {name: status, type: string, accepted: [open, paid]}
  - {name: customer_id, type: date}
  - {name: missing_col, nullable: false}
"""


def args(tmp_path: Path, new: str = NEW) -> list[str]:
    (tmp_path / "old.sql").write_text(OLD)
    (tmp_path / "new.sql").write_text(new)
    (tmp_path / "contract.yaml").write_text(CONTRACT)
    return [
        "diff",
        "--before",
        str(tmp_path / "old.sql"),
        "--after",
        str(tmp_path / "new.sql"),
        "--database",
        build(tmp_path / "w.duckdb"),
        "--key",
        "order_id",
        "--contract",
        str(tmp_path / "contract.yaml"),
    ]


def test_contract_names_broken_rules(tmp_path: Path) -> None:
    result = runner.invoke(app, [*args(tmp_path), "--format", "json"])
    assert result.exit_code == 0, result.output
    block = json.loads(result.output)["contract"]
    broken = {(r["column"], r["rule"]): r["after"] for r in block["broken"]}
    assert broken == {
        ("order_id", "unique"): 5,
        ("amount", ">= 0"): 105,
        ("status", "accepted values"): 105,
        ("*", "no extra columns"): 1,
    }
    rules = {(r["column"], r["rule"]): (r["before"], r["after"]) for r in block["rules"]}
    assert rules[("customer_id", "type date")] == (1, 1)
    assert rules[("missing_col", "present")] == (1, 1)
    assert rules[("missing_col", "not empty")] == (1, 1)
    assert block["before"]["grade"] == "B"
    assert block["after"]["grade"] == "F"


def test_contract_text_and_fail_on(tmp_path: Path) -> None:
    result = runner.invoke(app, [*args(tmp_path), "--fail-on", "contract_broken>0"])
    assert result.exit_code == 1
    assert "broken: order_id unique" in result.output
    swapped = [*args(tmp_path)]
    swapped[2], swapped[4] = swapped[4], swapped[2]
    fixed = runner.invoke(app, swapped)
    assert "fixed: order_id unique" in fixed.output


def test_html_report(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("<script>alert(1)</script> JOIN fans out")
    page = tmp_path / "report.html"
    result = runner.invoke(
        app, [*args(tmp_path), "--html", str(page), "--notes", str(tmp_path / "notes.txt")]
    )
    assert result.exit_code == 0, result.output
    html = page.read_text()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "not measured" in html and "Contract: orders" in html
    data = re.search(r'id="libra-report">(.*?)</script>', html, re.S)
    assert data is not None and json.loads(data.group(1))["after"]["rows"] == 105


def test_html_errors(tmp_path: Path) -> None:
    base = args(tmp_path)
    notes = runner.invoke(app, [*base, "--notes", str(tmp_path / "n.txt")])
    assert notes.exit_code == 2 and "--notes needs --html" in notes.output
    missing = runner.invoke(
        app, [*base, "--html", str(tmp_path / "r.html"), "--notes", str(tmp_path / "n.txt")]
    )
    assert missing.exit_code == 2 and "cannot read" in missing.output
    unwritable = runner.invoke(app, [*base, "--html", str(tmp_path / "no" / "r.html")])
    assert unwritable.exit_code == 2 and "cannot write" in unwritable.output


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("name: x\ncolumns: []\n", "columns"),
        ("name: [\n", "contract"),
        ("name: x\ncolumns: [{name: a, type: blob}]\n", "type"),
    ],
)
def test_bad_contracts(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "c.yaml"
    path.write_text(text)
    with pytest.raises(FatalError, match=message):
        load(path)
    with pytest.raises(FatalError, match="cannot read contract"):
        load(tmp_path / "none.yaml")


def test_grades() -> None:
    assert [grade(s) for s in (100, 92, 85, 75, 65, 10)] == ["A+", "A", "B", "C", "D", "F"]
