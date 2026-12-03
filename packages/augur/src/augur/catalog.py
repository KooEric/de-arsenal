"""스키마 카탈로그 — Parquet 레이크에서 테이블/컬럼/샘플값을 뽑아 검색 단위로 만든다.

RAG의 "R"은 여기서 만든 SchemaDoc을 대상으로 한다. 샘플값을 넣는 이유: LLM이
`status = 'PAID'`처럼 존재하지 않는 리터럴을 지어내는 실패(HALLUCINATED_LITERAL)를
줄이기 위해. 카탈로그는 JSON으로 저장되며 질문마다 재스캔하지 않는다.

표본은 색인 시점에 분류(``arsenal_core.security.classify``)해 categorical이면서 민감하지
않은 컬럼의 것만 저장한다(G3). 디스크의 catalog.json에도 민감 값이 남지 않는다.
"""

import json
import typing as t
from pathlib import Path

import duckdb
from pydantic import BaseModel, ConfigDict

from arsenal_core.errors import FatalError
from arsenal_core.security import ColumnProfile, Overrides, Sensitivity, classify, llm_columns
from arsenal_core.security.sensitivity import is_plain_dtype
from augur.masking import safe_error

# Up to 20 values per categorical column: a 7-row product table fits whole, and a
# 50-value column (CATEGORICAL_MAX_DISTINCT) still adds only a few hundred characters.
MAX_SAMPLE_VALUES = 20
# Values read per column for classification. Above CATEGORICAL_MAX_DISTINCT (50), so every
# value of a categorical column is checked against the PII patterns, not just the top 20.
CLASSIFY_SAMPLE_VALUES = 100
SAMPLE_ROW_LIMIT = 10_000


class ColumnDoc(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    dtype: str
    samples: tuple[str, ...] = ()  # categorical, non-sensitive columns only
    # Catalogs written before 0.9 lack this; PLAIN then means "send no samples".
    sensitivity: Sensitivity = Sensitivity.PLAIN


class SchemaDoc(BaseModel):
    model_config = ConfigDict(frozen=True)
    table: str
    path: str  # DuckDB에서 FROM에 쓸 경로 (glob 허용)
    row_count: int
    columns: tuple[ColumnDoc, ...]

    def render(self) -> str:
        """프롬프트에 들어가는 형태. 짧고 결정적이어야 캐시·diff가 가능하다.

        컬럼은 ``llm_columns``를 거친다(이중 안전장치): categorical이 아니면 표본을 빼고,
        categorical이어도 PII·인젝션처럼 보이는 값은 뺀다."""
        view = llm_columns(
            [
                (ColumnProfile(name=c.name, dtype=c.dtype, samples=c.samples), c.sensitivity)
                for c in self.columns
            ]
        )
        cols = ", ".join(
            f"{c.name} {c.dtype}" + (f" e.g. {list(c.samples)}" if c.samples else "") for c in view
        )
        return f"TABLE {self.table} (source: '{self.path}', rows={self.row_count})\n  {cols}"

    def column_names(self) -> frozenset[str]:
        return frozenset(c.name.lower() for c in self.columns)


class Catalog(BaseModel):
    model_config = ConfigDict(frozen=True)
    tables: tuple[SchemaDoc, ...]
    # sha256 of the sensitivity.yaml used at index time ("" = no overrides, or pre-0.9).
    overrides_digest: str = ""

    def get(self, table: str) -> SchemaDoc | None:
        return next((d for d in self.tables if d.table == table), None)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Catalog":
        if not path.exists():
            raise FatalError(f"catalog not found: {path} (run `augur index` first)")
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


def staleness(catalog_path: Path, catalog: Catalog, overrides: Overrides) -> str | None:
    """Why the catalog no longer matches the current ``sensitivity.yaml``, or ``None``."""
    raw = t.cast(object, json.loads(catalog_path.read_text(encoding="utf-8")))
    if isinstance(raw, dict) and "overrides_digest" not in raw:
        return f"{catalog_path} predates column sensitivity classification"
    if catalog.overrides_digest != overrides.digest():
        return f"sensitivity.yaml changed since {catalog_path} was built"
    return None


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _quote_path(path: str) -> str:
    """A path as a SQL string literal (``'`` doubled)."""
    return "'" + path.replace("'", "''") + "'"


ColumnStats = tuple[tuple[str, ...], int | None, int, int | None]


def _column_stats(
    con: duckdb.DuckDBPyConnection, path: str, column: str, dtype: str
) -> ColumnStats:
    """(most frequent values, distinct count, non-null rows, rarest value's count).

    All four are counted over the same first SAMPLE_ROW_LIMIT rows, NULLs excluded, as
    ``ColumnProfile`` requires. Plain dtypes (numbers, dates, booleans, …) are not read:
    ``((), None, 0, None)``."""
    if is_plain_dtype(dtype):
        return (), None, 0, None
    col = _quote_ident(column)
    sql = (
        f"WITH base AS (SELECT {col} AS raw FROM {_quote_path(path)} LIMIT {SAMPLE_ROW_LIMIT}),"
        " grouped AS (SELECT raw, count(*) AS n FROM base WHERE raw IS NOT NULL GROUP BY raw)"
        " SELECT CAST(raw AS VARCHAR) AS v, count(*) OVER () AS d,"
        " sum(n) OVER () AS non_null, min(n) OVER () AS least"
        f" FROM grouped ORDER BY n DESC, v LIMIT {CLASSIFY_SAMPLE_VALUES}"
    )
    rows = t.cast(list[tuple[t.Any, int, int, int]], con.execute(sql).fetchall())
    if not rows:
        return (), 0, 0, None
    _, distinct, non_null, least = rows[0]
    return tuple(str(r[0]) for r in rows), int(distinct), int(non_null), int(least)


def _stored_samples(values: tuple[str, ...], name: str, dtype: str) -> tuple[str, ...]:
    """The samples ``render`` would send (``llm_columns`` filter), so disk equals egress."""
    profile = ColumnProfile(name=name, dtype=dtype, samples=values)
    (view,) = llm_columns([(profile, Sensitivity.CATEGORICAL)])
    return view.samples[:MAX_SAMPLE_VALUES]


def _column_doc(
    con: duckdb.DuckDBPyConnection,
    table: str,
    path: str,
    name: str,
    dtype: str,
    *,
    overrides: Overrides,
    dataset_pii: bool,
    samples: bool,
) -> ColumnDoc:
    values, distinct, non_null, least = _column_stats(con, path, name, dtype)
    profile = ColumnProfile(
        name=name,
        dtype=dtype,
        samples=values,
        distinct_count=distinct,
        row_count=non_null,
        min_value_count=least,
    )
    sensitivity = classify(profile, override=overrides.lookup(table, name), dataset_pii=dataset_pii)
    keep = samples and sensitivity is Sensitivity.CATEGORICAL
    return ColumnDoc(
        name=name,
        dtype=dtype,
        samples=_stored_samples(values, name, dtype) if keep else (),
        sensitivity=sensitivity,
    )


def describe(
    table: str,
    path: str,
    *,
    overrides: Overrides,
    dataset_pii: bool = False,
    samples: bool = True,
) -> SchemaDoc:
    """Parquet 경로 하나를 SchemaDoc으로. DuckDB 에러는 FatalError로 변환.

    컬럼마다 색인 시점에 분류하고, categorical(민감하지 않음) 컬럼의 표본만 저장한다.
    ``samples=False``면 분류는 하되 표본은 하나도 저장하지 않는다."""
    con = duckdb.connect()
    try:
        source = _quote_path(path)
        desc = con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
        count_row = t.cast(tuple[int], con.execute(f"SELECT count(*) FROM {source}").fetchone())
        columns = tuple(
            _column_doc(
                con,
                table,
                path,
                str(r[0]),
                str(r[1]),
                overrides=overrides,
                dataset_pii=dataset_pii,
                samples=samples,
            )
            for r in desc
        )
        return SchemaDoc(table=table, path=path, row_count=int(count_row[0]), columns=columns)
    except duckdb.Error as e:
        known = frozenset(name.casefold() for name in (table, path))
        detail = safe_error(str(e), known)
        raise FatalError(f"describe failed for {table} ({path}): {detail}") from None
    finally:
        con.close()


def build_catalog(
    sources: dict[str, str],
    *,
    overrides: Overrides | None = None,
    pii_datasets: frozenset[str] = frozenset(),
    samples: bool = True,
) -> Catalog:
    """{table_name: parquet_path_or_glob} → Catalog. 테이블명 순으로 정렬해 결정적."""
    used = overrides if overrides is not None else Overrides.empty()
    docs = tuple(
        describe(
            name,
            sources[name],
            overrides=used,
            dataset_pii=name in pii_datasets,
            samples=samples,
        )
        for name in sorted(sources)
    )
    return Catalog(tables=docs, overrides_digest=used.digest())
