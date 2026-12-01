"""augur CLI — auth / index / ask / eval / report. 러너 층: 여기서만 예외를 잡는다."""

import json
import sys
import time
import typing as t
from pathlib import Path
from typing import Annotated

import duckdb
import typer
import yaml

from arsenal_core.errors import ArsenalError, FatalError
from arsenal_core.version import version_callback
from augur import __version__
from augur.aquila_source import tables_from_aquila
from augur.catalog import Catalog, build_catalog
from augur.evaluate import load_cases, run_eval, summarize
from augur.generate import append_trace, ask
from augur.keys import (
    clear_credential,
    credentials_path,
    key_source,
    mask,
    resolve_api_key,
    save_credential,
)
from augur.llm import Provider, needs_api_key, provider_from_name

app = typer.Typer(help="Augur — 자연어 → SQL (schema RAG) + eval")


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=version_callback("de-augur", __version__),
        is_eager=True,
        help="Print the version and exit.",
    ),
) -> None:
    del version


auth_app = typer.Typer(help="API 키 설정 — 환경변수 → ~/.config/augur → 프롬프트 순으로 찾는다.")
app.add_typer(auth_app, name="auth")
DEFAULT_CATALOG = Path("./data/augur/catalog.json")
DEFAULT_TRACES = Path("./data/augur/traces.jsonl")
DEFAULT_EVAL_OUT = Path("./data/augur/eval")
DEFAULT_AQUILA = Path("./.arsenal/aquila.db")


PROVIDER_HELP = "anthropic | openai | local (OpenAI 호환 로컬 서버, --model 필수)"


def _provider(name: str, model: str | None) -> Provider:
    """local은 키가 없으니 키 해결(환경변수→파일→프롬프트)을 건너뛴다."""
    api_key = resolve_api_key(name) if needs_api_key(name) else ""
    return provider_from_name(name, model, api_key)


def _fail(e: Exception) -> t.NoReturn:
    typer.echo(f"error: {e}", err=True)
    raise typer.Exit(1) from e


@app.command()
def index(
    sources: Annotated[
        Path | None,
        typer.Argument(help="YAML: {tables: {name: './data/x/*.parquet'}} (or use --aquila)"),
    ] = None,
    catalog: Annotated[Path, typer.Option("--catalog")] = DEFAULT_CATALOG,
    aquila: Annotated[
        Path | None,
        typer.Option("--aquila", help="Read tables from an Aquila catalog (aquila.db)"),
    ] = None,
) -> None:
    """Parquet 소스를 스캔해 스키마 카탈로그를 만든다."""
    try:
        if sources is not None:
            data = t.cast(dict[str, t.Any], yaml.safe_load(sources.read_text(encoding="utf-8")))
            tables = {str(k): str(v) for k, v in data["tables"].items()}
        else:
            db = aquila or DEFAULT_AQUILA
            if aquila is None and not db.exists():
                raise FatalError("give a SOURCES yaml, or --aquila PATH to an Aquila catalog")
            tables = tables_from_aquila(db)
        cat = build_catalog(tables)
        cat.save(catalog)
    except (ArsenalError, OSError, KeyError) as e:
        _fail(e)
    typer.echo(f"indexed {len(cat.tables)} tables → {catalog}")


@app.command(name="ask")
def ask_cmd(
    question: str,
    catalog: Annotated[Path, typer.Option("--catalog")] = DEFAULT_CATALOG,
    provider: str = typer.Option("anthropic", "--provider", help=PROVIDER_HELP),
    model: Annotated[str | None, typer.Option("--model")] = None,
    top_k: int = typer.Option(3, "--top-k"),
    traces: Annotated[Path, typer.Option("--traces")] = DEFAULT_TRACES,
    show_sql: bool = typer.Option(True, "--show-sql/--no-show-sql"),
) -> None:
    """질문 → SQL → 실행. 모든 호출은 traces.jsonl에 남는다."""
    try:
        cat = Catalog.load(catalog)
        prov = _provider(provider, model)
        trace, rows = ask(question, cat, prov, top_k=top_k)
        append_trace(traces, trace)
    except ArsenalError as e:
        _fail(e)
    if show_sql:
        typer.echo(f"-- retrieved: {trace.retrieved_tables}\n{trace.sql}\n", err=True)
    if trace.error:
        typer.echo(f"error: {trace.error}", err=True)
        raise typer.Exit(1)
    for row in rows:
        typer.echo(json.dumps([str(v) for v in row], ensure_ascii=False))


@app.command(name="eval")
def eval_cmd(
    cases: Path,
    catalog: Annotated[Path, typer.Option("--catalog")] = DEFAULT_CATALOG,
    provider: str = typer.Option("anthropic", "--provider", help=PROVIDER_HELP),
    model: Annotated[str | None, typer.Option("--model")] = None,
    top_k: int = typer.Option(3, "--top-k"),
    out: Annotated[Path, typer.Option("--out")] = DEFAULT_EVAL_OUT,
    run_id: Annotated[str | None, typer.Option("--run-id")] = None,
) -> None:
    """케이스 파일 전체를 실행하고 실패 모드별 집계를 출력한다."""
    rid = run_id or time.strftime("%Y%m%dT%H%M%S")
    try:
        cat = Catalog.load(catalog)
        prov = _provider(provider, model)
        results = run_eval(load_cases(cases), cat, prov, top_k=top_k, run_id=rid, out_dir=out)
    except ArsenalError as e:
        _fail(e)
    summary = summarize(results)
    total = len(results)
    typer.echo(f"run_id={rid} provider={prov.name} top_k={top_k} n={total}")
    for mode, n in summary.items():
        typer.echo(f"  {mode:<20} {n:>4}  {n / total:6.1%}")
    typer.echo(f"→ {out / (rid + '.parquet')}")


@app.command()
def report(out: Annotated[Path, typer.Option("--out")] = DEFAULT_EVAL_OUT) -> None:
    """모든 run의 실패 모드 추이 — 개선 전후 비교용."""
    pattern = str(out / "*.parquet")
    try:
        with duckdb.connect() as con:
            con.sql(  # pyright: ignore[reportUnknownMemberType]
                f"SELECT run_id, provider, failure_mode, count(*) AS n FROM '{pattern}' "
                "GROUP BY 1,2,3 ORDER BY 1,3"
            ).show()
    except duckdb.Error as e:
        _fail(e)


@auth_app.command(name="set")
def auth_set(provider: Annotated[str, typer.Argument(help="anthropic | openai")]) -> None:
    """키를 숨김 입력으로 받아 사용자 설정 파일(0600)에 저장한다. 인자로는 받지 않는다."""
    api_key = str(typer.prompt(f"{provider} API key", hide_input=True))
    try:
        path = save_credential(provider, api_key)
    except ArsenalError as e:
        _fail(e)
    typer.echo(f"saved {provider} key → {path}")


@auth_app.command(name="status")
def auth_status() -> None:
    """프로바이더별로 키가 어디서 오는지(env | file | none) 보여준다. 값은 앞 4자리만."""
    for name in ("anthropic", "openai"):
        found = key_source(name)
        if found is None:
            typer.echo(f"{name:<10} none")
        else:
            typer.echo(f"{name:<10} {found[0]:<5} {mask(found[1])}")
    typer.echo(f"file: {credentials_path()}")


@auth_app.command(name="clear")
def auth_clear(provider: Annotated[str, typer.Argument(help="anthropic | openai")]) -> None:
    """설정 파일에서 키를 지운다 (환경변수는 건드리지 않는다)."""
    try:
        removed = clear_credential(provider)
    except ArsenalError as e:
        _fail(e)
    typer.echo(f"{'cleared' if removed else 'nothing stored for'} {provider}")


if __name__ == "__main__":
    sys.exit(app())
