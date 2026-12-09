"""파이프라인 YAML의 Pydantic 모델. 선언이 인터페이스다 — extra는 거부.

YAML 전체 형태: docs/02-architecture.md "파이프라인 YAML 스펙"
SourceSpec은 discriminated union(rest/file/database/python/dlt)이다. 기존 이름
`SourceSpec`은 union 별칭으로 유지해 M1 코드의 import가 깨지지 않게 한다 — 단,
`SourceSpec(type="rest", ...)` 같은 직접 생성자 호출은 더 이상 불가하다
(Annotated[Union[...], ...]는 호출 불가). REST 소스를 직접 만들 때는
`RestSourceSpec`을 사용한다 (M1의 REST 필드를 그대로 옮긴 것 — 필드 호환).
필드 확장 계획: M2에서 pagination.mode(page/cursor), sink.type(duckdb/postgres),
auth, validate 블록 추가. P1 필드는 이름을 미리 예약해 하위 호환을 지킨다.
"""

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


_PAGE_NUMBER_PARAMS = frozenset({"page", "page_number", "pagenumber", "page_no", "pageno"})


class PaginationSpec(_Frozen):
    mode: Literal["offset", "page", "cursor", "link"]
    param: str = "offset"
    size_param: str = "limit"
    size: int = 100
    start_page: int = 1  # "page" 모드의 시작 페이지 번호
    cursor_param: str | None = None  # "cursor" 모드: 커서를 실어 보낼 요청 파라미터명
    cursor_path: str | None = None  # "cursor" 모드: 응답에서 다음 커서를 읽을 dot-path
    record_path: str | None = None  # envelope 내 레코드 배열의 dot-path (None=응답 자체가 배열)
    stop_on: Literal["short_page", "empty_page"] = Field(
        default="short_page",
        description=(
            "offset/page modes: when to stop. `short_page` stops at the first page with "
            "fewer than `size` rows, which ends the run after ONE page if the server caps "
            "its page size below `size`. `empty_page` keeps going until a page has no rows "
            "(one extra request) and is safe when the server's cap is unknown."
        ),
    )

    @model_validator(mode="after")
    def _cursor_fields_required(self) -> "PaginationSpec":
        if self.mode == "cursor" and not (self.cursor_param and self.cursor_path):
            raise ValueError("cursor mode requires cursor_param and cursor_path")
        return self

    @model_validator(mode="after")
    def _offset_mode_not_page_numbered(self) -> "PaginationSpec":
        # offset 모드는 0, size, 2*size, … 를 보낸다. 이를 페이지 번호 파라미터에
        # 실으면 page=0 → page=size로 건너뛰어 대부분의 데이터를 조용히 놓친다
        # (GitHub issues 21건 중 6건만 수집하고 "성공"으로 끝난 실측 사례).
        if self.mode == "offset" and self.param.lower() in _PAGE_NUMBER_PARAMS:
            raise ValueError(
                f"offset mode sends row offsets (0, {self.size}, {2 * self.size}, …), "
                f"but param {self.param!r} looks page-numbered; use "
                f"`mode: page, param: {self.param}` instead"
            )
        return self


class RateLimitSpec(_Frozen):
    rps: float = Field(gt=0)  # M2: 토큰 버킷 + 429 적응 감속. 0/음수는 TokenBucket의
    # 1.0/rps 계산에서 ZeroDivisionError/역방향 스로틀로 이어져 여기서 차단한다.


class AuthSpec(_Frozen):
    """REST 소스 인증 (M2). static_token은 헤더에 그대로, oauth2는 client_credentials
    흐름으로 토큰을 획득/갱신한다 (구현은 M2-D 이후, 여기는 모델만)."""

    type: Literal["static_token", "oauth2_client_credentials"]
    token_env: str | None = None
    token_url: str | None = None
    client_id_env: str | None = None
    client_secret_env: str | None = None
    expiry_buffer_s: int = 60

    @model_validator(mode="after")
    def _required_fields_for_type(self) -> "AuthSpec":
        if self.type == "static_token" and not self.token_env:
            raise ValueError("static_token auth requires token_env")
        if self.type == "oauth2_client_credentials":
            missing = [
                name
                for name, value in (
                    ("token_url", self.token_url),
                    ("client_id_env", self.client_id_env),
                    ("client_secret_env", self.client_secret_env),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"oauth2_client_credentials auth requires {', '.join(missing)}")
        return self


class RestSourceSpec(_Frozen):
    """REST API 소스 — M1 SourceSpec의 필드를 그대로 옮긴 것 (하위 호환)."""

    type: Literal["rest"]
    url: str
    headers: dict[str, str] = {}
    pagination: PaginationSpec
    rate_limit: RateLimitSpec | None = None
    encoding: str = "utf-8"  # M2: euc-kr 등 비UTF-8 처리
    auth: AuthSpec | None = None
    # M2-H: Notion 검색(`POST /v1/search`)처럼 페이지네이션 파라미터를 쿼리가 아니라
    # JSON 바디로 실어야 하는 API가 있다 — GET이 기본값이라 기존 스펙은 영향받지 않는다.
    method: Literal["GET", "POST"] = "GET"
    body: dict[str, Any] | None = None  # method="POST"일 때 요청에 실을 정적 JSON 바디


class FileSourceSpec(_Frozen):
    """로컬 파일 소스 (M2 Task 2.11) — csv/jsonl/excel to Arrow."""

    type: Literal["file"]
    path: str  # 글롭 (예: "./raw/**/*.csv")
    format: Literal["auto", "csv", "jsonl", "excel"] = "auto"
    encoding: str = "utf-8"
    null_values: list[str] = Field(
        default_factory=lambda: [""],
        description=(
            "CSV cell values read as null. Default is only the empty cell: tokens such as "
            "'NA' are real data (North America, Namibia). Add them explicitly if the file "
            "uses them as null markers."
        ),
    )
    column_types: dict[str, Literal["string", "int64", "float64", "bool", "date", "timestamp"]] = (
        Field(
            default_factory=dict,
            description=(
                "CSV only. Pin a column's type instead of inferring it per file, e.g. "
                "`{zip: string}`. A named column missing from a file is an error."
            ),
        )
    )
    detect_changes: bool = Field(
        default=False,
        description=(
            "By default a file is ingested once, by its path: editing or overwriting an "
            "already-ingested file changes nothing. Set true to also key on the file's "
            "content, so a changed file is ingested again. Requires an upsert sink "
            "(`duckdb` or `postgres`): a Parquet sink would keep both versions."
        ),
    )
    allow_empty: bool = Field(
        default=False,
        description=(
            "By default a `path` that matches no files is an error (a wrong path looks "
            "exactly like 'nothing to do'). Set true for a drop folder that may be empty."
        ),
    )


class SplitSpec(_Frozen):
    key: str  # 단조 증가 키 (PK/serial/타임스탬프)
    chunk: int = Field(default=100_000, gt=0)  # 0/음수는 무한 루프로 이어져 검증 단계에서 차단


class DatabaseSourceSpec(_Frozen):
    """운영 DB 소스 (M2 Task 2.12 / M2-G).

    dialect="sqlite"는 Python 표준 sqlite3 드라이버. dialect="postgres"/"mysql"은
    DuckDB scanner(ATTACH, docs/09 수 1)로 구현된다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    type: Literal["database"]
    dialect: Literal["postgres", "mysql", "sqlite"] | None = None
    dsn_env: str | None = None  # DSN은 환경변수로만 (비밀 원칙)
    from_: str | None = Field(
        default=None,
        alias="from",
        description=(
            "Name of a source registered with fons (`fons add`), in place of dialect and "
            "dsn_env. Its kind gives the dialect; its ${VAR} references are read when the "
            "pipeline runs."
        ),
    )
    table: str
    split: SplitSpec

    @model_validator(mode="after")
    def _one_way_to_connect(self) -> "DatabaseSourceSpec":
        if self.from_ is not None:
            if self.dialect is not None or self.dsn_env is not None:
                raise ValueError(
                    "give either `from` (a fons source) or `dialect` with `dsn_env`, not both"
                )
        elif self.dialect is None or self.dsn_env is None:
            raise ValueError(
                "a database source needs `dialect` and `dsn_env`, or `from` naming a fons source"
            )
        return self


class PythonSourceSpec(_Frozen):
    """커스텀 Python 소스 탈출구 (M2 Task 2.13). P1 dlt 래퍼의 기반 메커니즘."""

    type: Literal["python"]
    target: str  # "pkg.module:ClassName" — Source 프로토콜 구현체
    options: dict[str, Any] = {}  # 생성자 첫 인자로 전달


class DltSourceSpec(_Frozen):
    """Optional dlt source adapter (target is a user-owned source function)."""

    type: Literal["dlt"]
    target: str  # "package.module:source_function"
    options: dict[str, Any] = {}
    resources: list[str] | None = None
    batch_size: int = Field(default=10_000, gt=0)


SourceSpec = Annotated[
    RestSourceSpec | FileSourceSpec | DatabaseSourceSpec | PythonSourceSpec | DltSourceSpec,
    Field(discriminator="type"),
]


class ParquetSinkSpec(_Frozen):
    type: Literal["parquet"]
    # str로 보관 — Path로 파싱하면 "s3://bucket/x" 같은 URI 스킴이 "s3:/bucket/x"로
    # 정규화되어 훼손된다 (P1 httpfs/S3 싱크가 이 필드를 그대로 쓴다). sink/엔진이
    # 파일시스템 연산이 필요한 지점에서 Path(...)로 감싸 해석한다.
    path: str

    @field_validator("path", mode="before")
    @classmethod
    def _coerce_path_to_str(cls, v: object) -> object:
        if isinstance(v, Path):
            return str(v)
        return v


def _merge_key_non_empty(v: list[str]) -> list[str]:
    """merge_key가 비어 있으면 DELETE/ON CONFLICT의 매치 조건이 없어 전체 테이블을
    지우거나(duckdb) 제약을 만들 수 없다(postgres) — 생성 시점에 차단한다 (M2-F FIX 4)."""
    if len(v) < 1:
        raise ValueError("merge_key must have at least one column")
    return v


class DuckDBSinkSpec(_Frozen):
    """DuckDB 파일 싱크 (M2) — temp 테이블 → MERGE로 멱등 upsert."""

    type: Literal["duckdb"]
    path: str
    table: str
    merge_key: list[str]

    @field_validator("merge_key")
    @classmethod
    def _merge_key_non_empty(cls, v: list[str]) -> list[str]:
        return _merge_key_non_empty(v)


class PostgresSinkSpec(_Frozen):
    """Postgres 싱크 (M2) — merge_key 기준 upsert."""

    type: Literal["postgres"]
    dsn_env: str
    table: str
    merge_key: list[str]

    @field_validator("merge_key")
    @classmethod
    def _merge_key_non_empty(cls, v: list[str]) -> list[str]:
        return _merge_key_non_empty(v)


class RedshiftSinkSpec(_Frozen):
    """Amazon Redshift sink (experimental): staged delete + insert on `merge_key`."""

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    type: Literal["redshift"]
    dsn_env: str | None = Field(
        default=None,
        description="Environment variable holding `redshift://user:password@host:5439/database`.",
    )
    from_: str | None = Field(
        default=None,
        alias="from",
        description="Name of a fons `redshift` source (`fons add`), in place of dsn_env.",
    )
    table: str = Field(description="Target table, optionally `schema.table`.")
    merge_key: list[str]
    load: Literal["insert", "copy"] = Field(
        default="insert",
        description=(
            "`insert`: multi-row INSERT over the connection; fine for thousands of rows. "
            "`copy`: write each batch as Parquet under `staging_path` and COPY it; use "
            "this for large loads."
        ),
    )
    staging_path: str | None = Field(
        default=None, description="`copy` only. S3 prefix for staged files, `s3://bucket/prefix`."
    )
    iam_role_env: str | None = Field(
        default=None,
        description="`copy` only. Environment variable holding the IAM role ARN COPY assumes.",
    )

    @field_validator("merge_key")
    @classmethod
    def _merge_key_non_empty(cls, v: list[str]) -> list[str]:
        return _merge_key_non_empty(v)

    @model_validator(mode="after")
    def _one_way_to_connect(self) -> "RedshiftSinkSpec":
        if (self.dsn_env is None) == (self.from_ is None):
            raise ValueError("give either `dsn_env` or `from` (a fons redshift source)")
        return self

    @model_validator(mode="after")
    def _copy_needs_staging(self) -> "RedshiftSinkSpec":
        if self.load == "copy":
            if not self.staging_path or not self.iam_role_env:
                raise ValueError("load: copy requires staging_path and iam_role_env")
            if not self.staging_path.lower().startswith("s3://"):
                raise ValueError("staging_path must be an s3:// URL")
        return self


class IcebergSinkSpec(_Frozen):
    """Apache Iceberg sink (experimental), written with pyiceberg.

    Trino, Spark, Athena and Snowflake read the same table through the catalog.
    """

    type: Literal["iceberg"]
    catalog: dict[str, str] = Field(
        description=(
            "pyiceberg catalog properties, e.g. `{type: rest, uri: https://..., warehouse: "
            "s3://bucket/wh}` or `{type: glue}`. Put secrets in `${ENV_VAR}`. An optional "
            "`name` sets the catalog name (default `arsenal`), which a SQL catalog records."
        )
    )
    table: str = Field(description="`namespace.table`.")
    merge_key: list[str] = Field(
        default_factory=list,
        description=(
            "With keys: rows are upserted on them. Without: batches are appended, and a "
            "batch that was already committed (same unit) is not appended again."
        ),
    )

    @field_validator("table")
    @classmethod
    def _table_has_a_namespace(cls, v: str) -> str:
        parts = v.split(".")
        if len(parts) < 2 or not all(parts):
            raise ValueError("iceberg table must be `namespace.table`")
        return v


# Sinks every tool can write to (Pugio pipelines and Hasta streams).
SinkSpec = Annotated[
    ParquetSinkSpec | DuckDBSinkSpec | PostgresSinkSpec,
    Field(discriminator="type"),
]

# Sinks a Pugio pipeline can write to. Redshift is batch-only for now.
PipelineSinkSpec = Annotated[
    ParquetSinkSpec | DuckDBSinkSpec | PostgresSinkSpec | RedshiftSinkSpec | IcebergSinkSpec,
    Field(discriminator="type"),
]


class ValidateRule(_Frozen):
    field: str
    not_null: bool = False
    unique: bool = False
    min: float | None = None
    max: float | None = None


class ValidateSpec(_Frozen):
    rules: list[ValidateRule]
    on_violation: Literal["block", "quarantine", "split", "warn"] = Field(
        default="quarantine",
        description=(
            "`block`: fail the run. `quarantine`: set the whole unit (page, file) aside and "
            "load none of it. `split`: load the rows that pass and set only the failing "
            "rows aside. `warn`: load everything and log. Real data usually has a few bad "
            "rows in every unit, where `quarantine` loads nothing."
        ),
    )


class ContractColumnSpec(_Frozen):
    name: str
    type: str = Field(description="Arrow type string, for example int64 or string")
    nullable: bool = True


class ContractSpec(_Frozen):
    columns: list[ContractColumnSpec] = Field(min_length=1)
    allow_extra: bool = False
    on_violation: Literal["block", "quarantine", "warn"] = "block"


class PipelineSpec(_Frozen):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    name: str
    # str로 보관 — ParquetSinkSpec.path와 같은 규약. Path 기본값은 JSON 스키마
    # 직렬화가 호스트의 경로 flavour에 묶여, Windows에서 생성한 산출물이
    # Linux/macOS 것과 달라진다(생성 문서 `--check` CI 게이트가 깨진다).
    # 파일시스템 연산이 필요한 지점에서 Path(...)로 감싸 해석한다.
    state_dir: str = ".arsenal"
    source: SourceSpec
    sink: PipelineSinkSpec
    validation: ValidateSpec | None = Field(default=None, alias="validate")
    contract: ContractSpec | None = None
    schema_drift: Literal["allow", "warn", "block"] = Field(
        default="allow",
        description="Policy when the observed source schema differs from the last snapshot.",
    )

    @field_validator("state_dir", mode="before")
    @classmethod
    def _coerce_state_dir_to_str(cls, v: object) -> object:
        if isinstance(v, Path):
            return str(v)
        return v

    @model_validator(mode="after")
    def _detect_changes_needs_an_upsert_sink(self) -> "PipelineSpec":
        if (
            self.source.type == "file"
            and self.source.detect_changes
            and (
                self.sink.type == "parquet"
                or (self.sink.type == "iceberg" and not self.sink.merge_key)
            )
        ):
            raise ValueError(
                "source.detect_changes re-ingests a changed file as a new unit; a parquet "
                "sink (or an iceberg sink without merge_key) would then hold the old and the "
                "new rows. Use a sink that upserts on merge_key, or leave detect_changes off"
            )
        return self

    @field_validator("name")
    @classmethod
    def _name_is_path_safe(cls, v: str) -> str:
        """name은 `state_dir/{name}.db`와 `dlq/{name}/`에 그대로 꽂힌다 (M2-E FIX 8) —
        경로 구분자나 `..`가 섞이면 상태 DB/DLQ 경로를 다른 디렉터리로 탈출시킬 수
        있어 여기서 차단한다."""
        if "/" in v or "\\" in v or ".." in v:
            raise ValueError(
                f"pipeline name must not contain '/', '\\\\', or '..' (path-safety): {v!r}"
            )
        return v
