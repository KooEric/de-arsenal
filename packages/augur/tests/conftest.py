from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from aquila import service
from aquila.store import CatalogStore
from arsenal_core.security import Overrides
from augur.catalog import Catalog, build_catalog
from augur.fixture import TABLE_NAMES, make
from augur.llm import Completion, FakeProvider

WriteParquet = Callable[[Path, Mapping[str, Sequence[object]]], str]


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("data")
    make(d)
    return d


@pytest.fixture(scope="session")
def catalog(data_dir: Path) -> Catalog:
    return build_catalog({n: f"{data_dir}/{n}/*.parquet" for n in TABLE_NAMES})


def _write_parquet(directory: Path, columns: Mapping[str, Sequence[object]]) -> str:
    path = directory / "part-0.parquet"
    pq.write_table(pa.table(dict(columns)), path)  # pyright: ignore[reportUnknownMemberType]
    return path.as_posix()


@pytest.fixture
def write_parquet() -> WriteParquet:
    """``write_parquet(dir, {column: values})`` → path of a one-file Parquet table."""
    return _write_parquet


@pytest.fixture
def overrides_empty() -> Overrides:
    return Overrides.empty()


@dataclass(frozen=True)
class RecordingProvider(FakeProvider):
    """FakeProvider that keeps every user prompt it was sent, in order."""

    prompts: list[str] = field(default_factory=list[str])

    def complete(self, system: str, user: str) -> Completion:
        self.prompts.append(user)
        return super().complete(system, user)


@pytest.fixture
def pii_catalog(tmp_path: Path) -> Catalog:
    """One table whose ``contact`` column holds emails under a harmless name."""
    table_dir = tmp_path / "people"
    table_dir.mkdir()
    _write_parquet(table_dir, {"id": [1, 2, 3], "contact": ["kim@example.com"] * 3})
    return build_catalog({"people": f"{table_dir.as_posix()}/*.parquet"})


@pytest.fixture
def fake_provider_failing_once(pii_catalog: Catalog) -> RecordingProvider:
    """First SQL fails with DuckDB's `Could not convert string 'kim@example.com' to INT32`."""
    people = pii_catalog.get("people")
    assert people is not None
    bad = f"SELECT CAST(contact AS INTEGER) FROM '{people.path}'"
    return RecordingProvider(
        {"Fixed SQL": f"SELECT count(*) FROM '{people.path}'", "How many": bad}
    )


@pytest.fixture
def aquila_db_with_pii_tag(tmp_path: Path, data_dir: Path) -> Path:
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
    try:
        service.scan(store, [specs], root=tmp_path)
        orders = store.resolve("orders")
        customers = store.resolve("customers")
        assert orders is not None and customers is not None
        store.set_tags(orders.dataset_id, {"pii": "true"})
        store.set_tags(customers.dataset_id, {"pii": "false", "owner": "crm"})
    finally:
        store.close()
    return db


@pytest.fixture(autouse=True)
def no_gateway_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """개발자 셸의 게이트웨이 설정이 테스트에 새지 않게 한다."""
    for var in (
        "AUGUR_AI_GATEWAY",
        "CF_AIG_TOKEN",
        "AUGUR_GATEWAY_LOG_PAYLOAD",
        "AUGUR_GATEWAY_CACHE",
        "CLOUDFLARE_API_TOKEN",
        "CF_WORKERS_AI_TOKEN",
    ):
        monkeypatch.delenv(var, raising=False)
