"""생성 — 검색된 스키마 + 질문 → SQL. 모든 실행은 Trace 한 건을 남긴다.

설계 원칙:
- 프롬프트는 결정적(스키마 렌더 순서 고정, temperature 0). 같은 입력이면 같은 프롬프트.
- SELECT만 허용. DDL/DML은 실행 전에 차단(FatalError가 아니라 trace에 NON_SELECT로 기록).
  판정은 DuckDB 파서로 한다(문장 1개 + SELECT 종류). 실행 연결은 카탈로그 폴더 밖 파일·URL·
  확장 설치를 막는다. 모델이 규칙을 어겨도 쓰기·외부 접근이 일어나지 않게 하는 두 번째 벽.
- 자가 수정(repair)은 최대 1회. 무한 재시도는 실패를 숨긴다.
- LLM 출력 원문(raw)을 그대로 저장. 후처리로 잃는 정보가 없어야 사후 분석이 된다.
"""

import hashlib
import json
import os
import re
import time
import typing as t
from dataclasses import asdict, dataclass, field
from pathlib import Path

import duckdb

from arsenal_core.security import mask_pii, mask_secrets
from augur.catalog import Catalog, SchemaDoc
from augur.llm import Provider
from augur.retrieve import retrieve

MAX_REPAIR_ATTEMPTS = 1
FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
# A single- or double-quoted span in an error line ('' / "" escapes; an unterminated
# quote runs to the end of the line, since DuckDB may cut a long value short).
QUOTED_RE = re.compile(r"'((?:[^']|'')*)(?:'|$)|\"((?:[^\"]|\"\")*)(?:\"|$)")
SQL_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
WRITE_RE = re.compile(
    r"^\s*(insert|update|delete|create|drop|alter|truncate|copy|attach|detach|pragma|set|call"
    r"|export|import|install|load|vacuum|merge)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """You write DuckDB SQL for a local Parquet lake.
Rules:
- Output exactly one SQL statement and nothing else. No prose, no markdown fence.
- Reference tables ONLY by the quoted source path given in the schema,
  e.g. FROM './data/orders/*.parquet'.
- Use only columns listed in the schema.
- If the question cannot be answered from the schema, output exactly:
  SELECT 'UNANSWERABLE' AS reason
- Read-only: SELECT / WITH only."""


def build_user_prompt(question: str, docs: tuple[SchemaDoc, ...]) -> str:
    schema = "\n".join(d.render() for d in docs)
    return f"Schema:\n{schema}\n\nQuestion: {question}\nSQL:"


def extract_sql(raw: str) -> str:
    m = FENCE_RE.search(raw)
    text = m.group(1) if m else raw
    return text.strip().rstrip(";").strip()


def is_select(sql: str) -> bool:
    """문장이 정확히 하나이고 DuckDB가 SELECT로 파싱할 때만 True.

    첫 단어 정규식만으로는 `-- 주석\nCOPY ...`, `SELECT 1; COPY ...`,
    `EXPLAIN ANALYZE COPY ...`가 통과해 실제로 파일을 썼다. 파서가 문장 종류를 정한다.
    'SELEC ...' 같은 파싱 실패는 True로 두어 실행 단계의 EXEC_ERROR로 잡히게 한다 —
    파싱이 안 되는 문장은 실행될 수도 없고, 가드가 문법 오류까지 삼키면 실패 모드가 섞인다."""
    if not sql.strip() or WRITE_RE.match(sql):
        return False
    con = duckdb.connect()
    try:
        stmts = con.extract_statements(sql)
    except duckdb.Error:
        return True
    finally:
        con.close()
    return len(stmts) == 1 and stmts[0].type == duckdb.StatementType.SELECT


def allowed_dirs(catalog: Catalog) -> tuple[str, ...]:
    """카탈로그 경로(glob 허용)마다 glob 앞까지의 폴더를 절대 경로로. 실행은 이 안만 읽는다."""
    dirs: set[str] = set()
    for doc in catalog.tables:
        head = re.split(r"[*?\[{]", doc.path, maxsplit=1)[0]
        base = head if head.endswith(("/", os.sep)) else os.path.dirname(head)
        dirs.add(os.path.join(os.path.abspath(base or "."), ""))
    return tuple(sorted(dirs))


@dataclass
class Trace:
    question: str
    retrieved_tables: list[str]
    prompt_hash: str
    raw_completion: str
    sql: str
    executed: bool = False
    error: str | None = None
    repair_attempts: int = 0
    repair_raw: list[str] = field(default_factory=list[str])
    row_count: int | None = None
    columns: list[str] = field(default_factory=list[str])
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = ""
    model: str = ""

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


def _sandboxed(dirs: tuple[str, ...] | None) -> duckdb.DuckDBPyConnection:
    """확장 자동 설치·로드 끔. dirs가 있으면 그 폴더 밖 파일과 URL을 막고 설정을 잠근다.
    순서가 중요하다: enable_external_access=false 뒤에는 allowed_directories를 바꿀 수 없다."""
    con = duckdb.connect(
        config={"autoinstall_known_extensions": False, "autoload_known_extensions": False}
    )
    if dirs is not None:
        listed = ", ".join("'" + d.replace("'", "''") + "'" for d in dirs)
        con.execute(f"SET allowed_directories = [{listed}]")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    return con


def execute(
    sql: str, *, dirs: tuple[str, ...] | None = None
) -> tuple[list[str], list[tuple[t.Any, ...]]]:
    """dirs를 주면 그 폴더 안 파일만 읽는다(ask·eval은 카탈로그에서 구해 넘긴다)."""
    con = _sandboxed(dirs)
    try:
        rel = con.execute(sql)
        cols = [str(d[0]) for d in (rel.description or [])]
        rows = rel.fetchall()
        return cols, rows
    finally:
        con.close()


def known_identifiers(catalog: Catalog, sql: str = "") -> frozenset[str]:
    """Quoted text an error may repeat without leaking data, casefolded: the catalog's
    table names, column names and paths, plus words and quoted spans of ``sql`` (the
    LLM wrote that SQL, so echoing it back tells the LLM nothing new)."""
    names: set[str] = set()
    for doc in catalog.tables:
        names.update((doc.table, doc.path), (c.name for c in doc.columns))
    names.update(SQL_WORD_RE.findall(sql))
    for single, double in QUOTED_RE.findall(sql):
        names.update((single.replace("''", "'"), double.replace('""', '"')))
    return frozenset(name.casefold() for name in names if name)


def _mask_quoted(match: re.Match[str], known: frozenset[str]) -> str:
    single, double = match.group(1), match.group(2)
    quote, body = ("'", single) if single is not None else ('"', double)
    text = body.replace(quote * 2, quote)
    if text.casefold() in known:
        return match.group(0)
    closed = match.group(0).endswith(quote) and len(match.group(0)) > 1
    return f"{quote}***{quote}" if closed else f"{quote}***"


def safe_error(message: str, known: frozenset[str] = frozenset()) -> str:
    """DuckDB 오류 첫 줄에서 값을 가린다. 변환·JSON 오류는 실제 값을 인용한다
    (`Could not convert string 'kim@example.com' to INT32`). 이 문구는 수정 프롬프트로
    LLM에, trace로 디스크에 가므로 둘 다 이 함수를 거친다.

    따옴표 안의 글자는 ``known``(카탈로그 식별자·LLM이 쓴 SQL)에 없으면 모두 ``***``가
    되고, 그 뒤 따옴표 밖의 시크릿 패턴과 PII 패턴도 가린다."""
    lines = message.splitlines()
    if not lines:
        return ""
    line = QUOTED_RE.sub(lambda m: _mask_quoted(m, known), lines[0])
    return mask_pii(mask_secrets(line))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def ask(
    question: str, catalog: Catalog, provider: Provider, *, top_k: int = 3
) -> tuple[Trace, list[tuple[t.Any, ...]]]:
    """질문 → (Trace, rows). 실패해도 예외를 던지지 않고 Trace.error에 기록한다.
    이유: eval은 실패를 세는 도구라, 실패가 예외로 터지면 집계가 안 된다."""
    started = time.perf_counter()
    docs = retrieve(question, catalog, top_k=top_k)
    user = build_user_prompt(question, docs)
    completion = provider.complete(SYSTEM_PROMPT, user)
    sql = extract_sql(completion.text)
    trace = Trace(
        question=question,
        retrieved_tables=[d.table for d in docs],
        prompt_hash=_hash(SYSTEM_PROMPT + user),
        raw_completion=completion.text,
        sql=sql,
        provider=provider.name,
        model=completion.model,
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
    )
    rows: list[tuple[t.Any, ...]] = []
    if not is_select(sql):
        trace.error = "NON_SELECT: statement rejected before execution"
    else:
        rows = _execute_with_repair(trace, user, provider, catalog)
    trace.latency_ms = int((time.perf_counter() - started) * 1000)
    return trace, rows


def _execute_with_repair(
    trace: Trace, user: str, provider: Provider, catalog: Catalog
) -> list[tuple[t.Any, ...]]:
    dirs = allowed_dirs(catalog)
    sql = trace.sql
    for attempt in range(MAX_REPAIR_ATTEMPTS + 1):
        try:
            cols, rows = execute(sql, dirs=dirs)
            trace.executed, trace.sql, trace.columns, trace.row_count = True, sql, cols, len(rows)
            trace.error = None
            return rows
        except duckdb.Error as e:
            trace.error = safe_error(str(e), known_identifiers(catalog, sql))
            if attempt >= MAX_REPAIR_ATTEMPTS:
                return []
            repair_user = f"{user}\n\nPrevious SQL:\n{sql}\nDuckDB error: {trace.error}\nFixed SQL:"
            completion = provider.complete(SYSTEM_PROMPT, repair_user)
            trace.repair_attempts = attempt + 1
            trace.repair_raw.append(completion.text)
            trace.input_tokens += completion.input_tokens
            trace.output_tokens += completion.output_tokens
            sql = extract_sql(completion.text)
            if not is_select(sql):
                trace.error = "NON_SELECT: repair produced non-SELECT"
                return []
    return []


def append_trace(path: Path, trace: Trace) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(trace.to_json() + "\n")
