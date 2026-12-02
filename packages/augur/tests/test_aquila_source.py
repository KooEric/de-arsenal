"""AQ-4 DoD: Augur gives the same eval results with or without an Aquila catalog."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

import augur.cli as cli
from aquila import service
from aquila.store import CatalogStore
from arsenal_core.errors import FatalError
from arsenal_core.security import Sensitivity
from augur.aquila_source import pii_datasets_from_aquila, tables_from_aquila
from augur.catalog import Catalog, build_catalog
from augur.evaluate import load_cases, run_eval
from augur.fixture import TABLE_NAMES
from augur.llm import FakeProvider

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.yaml"


def aquila_db(tmp_path: Path, data_dir: Path) -> Path:
    specs = tmp_path / "specs"
    specs.mkdir()
    for name in TABLE_NAMES:
        spec = {
            "name": name,
            "source": {"type": "file", "path": f"./raw/{name}.csv"},
            "sink": {"type": "parquet", "path": str(data_dir / name)},
        }
        (specs / f"{name}.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")
    db = tmp_path / "aquila.db"
    store = CatalogStore(db)
    service.scan(store, [specs], root=tmp_path)
    store.close()
    return db


def test_aquila_tables_match_the_hand_written_sources(tmp_path: Path, data_dir: Path) -> None:
    tables = tables_from_aquila(aquila_db(tmp_path, data_dir))

    assert tables == {n: f"{data_dir.as_posix()}/{n}/*.parquet" for n in TABLE_NAMES}


def test_eval_results_are_identical_with_and_without_aquila(tmp_path: Path, data_dir: Path) -> None:
    # One path spelling for both runs: Augur matches table paths in SQL against the
    # catalog, so a Windows-native baseline vs POSIX Aquila paths would differ by spelling.
    root = data_dir.as_posix()
    from_aquila = build_catalog(tables_from_aquila(aquila_db(tmp_path, data_dir)))
    catalog = build_catalog({n: f"{root}/{n}/*.parquet" for n in TABLE_NAMES})
    cases = tuple(
        c.model_copy(update={"golden_sql": c.golden_sql.replace("./data", root)})
        for c in load_cases(CASES)
    )
    assert len(cases) == 42
    golden = FakeProvider({c.question: c.golden_sql for c in cases})

    def outcomes(cat: Catalog, run: str) -> list[tuple[str, str, str]]:
        results = run_eval(cases, cat, golden, run_id=run, out_dir=tmp_path / run)
        return [(r.case_id, r.failure_mode, r.retrieved_tables) for r in results]

    assert outcomes(from_aquila, "aquila") == outcomes(catalog, "yaml")


def test_index_reads_aquila_and_reports_a_missing_catalog(tmp_path: Path, data_dir: Path) -> None:
    out = tmp_path / "catalog.json"
    runner = CliRunner()
    db = aquila_db(tmp_path, data_dir)

    result = runner.invoke(cli.app, ["index", "--aquila", str(db), "--catalog", str(out)])
    assert result.exit_code == 0, result.output
    assert [t.table for t in Catalog.load(out).tables] == sorted(TABLE_NAMES)

    missing = runner.invoke(cli.app, ["index", "--aquila", str(tmp_path / "nope.db")])
    assert missing.exit_code == 1 and "aquila catalog not found" in missing.output
    with pytest.raises(FatalError):
        tables_from_aquila(tmp_path / "nope.db")


def test_index_without_sources_or_catalog_explains_both_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli.app, ["index"])

    assert result.exit_code == 1 and "--aquila" in result.output


def test_pii_tag_read_from_aquila(aquila_db_with_pii_tag: Path) -> None:
    assert pii_datasets_from_aquila(aquila_db_with_pii_tag) == frozenset({"orders"})
    with pytest.raises(FatalError):
        pii_datasets_from_aquila(aquila_db_with_pii_tag.parent / "nope.db")


def test_index_from_aquila_promotes_free_text_of_pii_datasets(
    tmp_path: Path, aquila_db_with_pii_tag: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = CatalogStore(aquila_db_with_pii_tag)
    products = store.resolve("products")
    assert products is not None
    store.set_tags(products.dataset_id, {"pii": "TRUE"})
    store.close()
    out = tmp_path / "catalog.json"
    result = CliRunner().invoke(
        cli.app, ["index", "--aquila", str(aquila_db_with_pii_tag), "--catalog", str(out)]
    )
    assert result.exit_code == 0, result.output
    cat = Catalog.load(out)

    def kinds(table: str) -> dict[str, Sensitivity]:
        doc = cat.get(table)
        assert doc is not None
        return {c.name: c.sensitivity for c in doc.columns}

    assert kinds("products")["product_name"] is Sensitivity.SENSITIVE  # free_text promoted
    assert kinds("orders")["status"] is Sensitivity.CATEGORICAL  # categorical stays
    assert kinds("customers")["city"] is Sensitivity.CATEGORICAL  # pii=false: untouched


def test_pii_tag_key_and_value_are_case_insensitive(aquila_db_with_pii_tag: Path) -> None:
    store = CatalogStore(aquila_db_with_pii_tag)
    try:
        for name, tags in (("products", {" PII ": "TRUE"}), ("customers", {"pii": "on"})):
            dataset = store.resolve(name)
            assert dataset is not None
            store.set_tags(dataset.dataset_id, tags)
    finally:
        store.close()
    assert pii_datasets_from_aquila(aquila_db_with_pii_tag) == frozenset(
        {"orders", "products", "customers"}
    )
