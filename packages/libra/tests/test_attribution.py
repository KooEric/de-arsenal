import json
from pathlib import Path
from typing import Any

import pytest
from _warehouse import build
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from libra.attribution import attribute, load_snapshot, usage_changes
from libra.cli import app

QUERY = "col:query:models/orders.sql#0"
TABLE = "table:query:models/orders.sql#0"
OLD = "SELECT o.order_id, o.customer_id, o.amount, o.status FROM orders o\n"
NEW = (
    "SELECT o.order_id, o.customer_id,\n"
    "  o.amount + 1 AS amount, o.status, 1 AS flag\n"
    "FROM orders o JOIN (SELECT order_id FROM orders UNION ALL SELECT order_id FROM extra) x\n"
    "  ON o.order_id = x.order_id\n"
)


def edge(kind: str, source: str | None, to: str, line: int, expression: str = "") -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": kind,
        "from": source,
        "to": to,
        "evidence": {"path": "models/orders.sql", "line": line},
    }
    if expression:
        body["expression"] = expression
    return body


def write_run(folder: Path, edges: list[Any], seeds: list[dict[str, Any]]) -> Path:
    folder.mkdir(parents=True)
    columns = [{"id": f"{QUERY}.amount", "defined": {"path": "models/orders.sql", "line": 2}}]
    (folder / "columns.json").write_text(json.dumps({"columns": columns, "edges": edges}))
    (folder / "changes.json").write_text(json.dumps({"column_impact": {"seeds": seeds}}))
    return folder


def runs(tmp_path: Path) -> tuple[Path, Path]:
    head = write_run(
        tmp_path / "head",
        [
            edge("transform", "col:orders.amount", f"{QUERY}.amount", 2, "o.amount + 1 AS amount"),
            edge("constant", None, f"{QUERY}.flag", 2, "1 AS flag"),
            edge("join_key", "col:orders.order_id", TABLE, 4),
            edge("join_key", "col:x.order_id", TABLE, 4),
            {"kind": "filter", "from": "col:orders.status", "to": TABLE, "evidence": "bad"},
            "not an edge",
        ],
        [
            {"column": f"{QUERY}.amount", "change": "redefined", "path": "models/orders.sql"},
            {"column": f"{QUERY}.flag", "change": "added", "path": "models/orders.sql"},
            {"column": f"{QUERY}.gone", "change": "removed", "path": "other/file.sql"},
            {"column": 3},
        ],
    )
    base = write_run(tmp_path / "base", [], [])
    return head, base


def repo(tmp_path: Path) -> list[str]:
    models = tmp_path / "repo" / "models"
    models.mkdir(parents=True)
    (models / "old.sql").write_text(OLD)
    (models / "orders.sql").write_text(NEW)
    database = build(tmp_path / "w.duckdb")
    return [
        "diff",
        "--before",
        str(models / "old.sql"),
        "--after",
        str(models / "orders.sql"),
        "--database",
        database,
        "--key",
        "order_id",
    ]


def test_report_points_at_join_and_redefined_column(tmp_path: Path) -> None:
    head, base = runs(tmp_path)
    args = [*repo(tmp_path), "--arche", str(head), "--arche-base", str(base)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert (
        "likely models/orders.sql:4 (added: JOIN key orders.order_id, x.order_id)" in result.output
    )
    assert "likely models/orders.sql:2 (redefined: o.amount + 1 AS amount)" in result.output
    assert "likely models/orders.sql:2 (added: 1 AS flag)" in result.output
    assert "not proof" in result.output
    markdown = CliRunner().invoke(app, [*args, "--format", "markdown"])
    assert "_Links marked likely" in markdown.output


def test_json_block_and_file_filter(tmp_path: Path) -> None:
    head, _ = runs(tmp_path)
    result = CliRunner().invoke(app, [*repo(tmp_path), "--arche", str(head), "--format", "json"])
    causes = json.loads(result.output)["likely_causes"]
    assert causes["base_snapshot"] is False
    assert set(causes["columns"]) == {"amount", "flag"}  # other/file.sql is filtered out
    assert causes["rows"]["dup_keys"][0]["change"] == "present"


def test_removed_usage_and_no_sql_path(tmp_path: Path) -> None:
    head = load_snapshot(write_run(tmp_path / "h", [], []))
    base = load_snapshot(
        write_run(tmp_path / "b", [edge("filter", "col:orders.status", TABLE, 5)], [])
    )
    changes = usage_changes(head, base, None)
    assert [(kind, c.change, c.where()) for kind, c in changes] == [
        ("filter", "removed", "models/orders.sql:5")
    ]
    assert usage_changes(None, None, None) == []


def test_bad_arche_folders(tmp_path: Path) -> None:
    with pytest.raises(FatalError, match="cannot read arche output"):
        load_snapshot(tmp_path)
    (tmp_path / "columns.json").write_text("[1]")
    with pytest.raises(FatalError, match="not a JSON object"):
        load_snapshot(tmp_path)


def test_arche_base_alone_is_refused(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, [*repo(tmp_path), "--arche-base", str(tmp_path)])
    assert result.exit_code == 2 and "--arche-base needs --arche" in result.output


def test_attribute_without_growth_has_no_row_causes(tmp_path: Path) -> None:
    from libra.compare import Report, Side

    head, base = runs(tmp_path)
    report = Report(
        "duckdb",
        True,
        "a",
        "b",
        ["order_id"],
        Side(1),
        Side(1),
        {"added": [], "removed": [], "retyped": []},
        keys=None,
    )
    assert attribute(report, head, base, None)["rows"] == {}


WHERE_OLD = "o.status = 'delivered' AND o.created_at >= '2025-11-01' AND o.channel <> 'web'"
WHERE_NEW = "o.status = 'delivered' AND o.created_at >= '2025-10-01' AND o.channel <> 'web'"


def where_run(folder: Path, condition: str) -> Path:
    return write_run(
        folder,
        [
            edge("filter", "col:orders.status", TABLE, 5, condition),
            edge("filter", "col:orders.created_at", TABLE, 6, condition),
            edge("filter", "col:orders.channel", TABLE, 7, condition),
        ],
        [],
    )


def test_changed_condition_names_only_the_part_that_changed(tmp_path: Path) -> None:
    head = load_snapshot(where_run(tmp_path / "h", WHERE_NEW))
    base = load_snapshot(where_run(tmp_path / "b", WHERE_OLD))
    changes = usage_changes(head, base, None)
    assert [(kind, c.change, c.where()) for kind, c in changes] == [
        ("filter", "changed", "models/orders.sql:6")
    ]
    detail = changes[0][1].detail
    assert detail.startswith("filter orders.created_at: ")
    assert "'2025-11-01' -> " in detail and detail.endswith("'2025-10-01'")
    assert "status" not in detail


def test_same_condition_and_unparsable_condition(tmp_path: Path) -> None:
    head = load_snapshot(where_run(tmp_path / "h", WHERE_OLD))
    base = load_snapshot(where_run(tmp_path / "b", WHERE_OLD))
    assert usage_changes(head, base, None) == []
    head = load_snapshot(where_run(tmp_path / "h2", "status IN ((("))
    changes = usage_changes(head, base, None)
    assert {c.change for _, c in changes} == {"changed"}  # whole text compared


def test_changed_filter_explains_changed_values(tmp_path: Path) -> None:
    head = where_run(tmp_path / "head", WHERE_NEW)
    base = where_run(tmp_path / "base", WHERE_OLD)
    diff = repo(tmp_path)
    result = CliRunner().invoke(app, [*diff, "--arche", str(head), "--arche-base", str(base)])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("rows with changed values"))
    assert "likely models/orders.sql:6 (changed: filter orders.created_at" in lines[at + 1]
    no_base = CliRunner().invoke(app, [*diff, "--arche", str(head), "--format", "json"])
    assert "changed_rows" not in json.loads(no_base.output)["likely_causes"]["rows"]
