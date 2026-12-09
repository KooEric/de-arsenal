"""augur CLI — auth / index / ask / eval / report / scorecard. 러너 층: 여기서만 예외를 잡는다."""

import json
import sys
import time
import typing as t
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import duckdb
import typer
import yaml

from arsenal_core.errors import ArsenalError, FatalError
from arsenal_core.security import load_overrides
from arsenal_core.version import version_callback
from augur import __version__
from augur.aquila_source import pii_datasets_from_aquila, tables_from_aquila
from augur.catalog import Catalog, build_catalog, staleness
from augur.evaluate import load_cases, run_eval, summarize
from augur.gateway import Gateway, gateway_from_env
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
from augur.scorecard import (
    build,
    fetch_gateway_logs,
    latest_run_id,
    load_run,
    read_fons_audit,
    read_gateway_logs,
    read_libra_reports,
    render,
)

# Exit codes shared by every DE Arsenal CLI: 0 ok, 1 the check found a problem, 2 the
# command could not run (bad spec, missing file, unreachable source).
EXIT_FAILURES = 1
EXIT_TOOL_ERROR = 2

app = typer.Typer(help="Augur — questions in plain words to SQL, with an eval harness.")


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


auth_app = typer.Typer(
    help="API keys: read from the environment, then ~/.config/augur, then a prompt."
)
app.add_typer(auth_app, name="auth")
DEFAULT_CATALOG = Path("./data/augur/catalog.json")
DEFAULT_TRACES = Path("./data/augur/traces.jsonl")
DEFAULT_EVAL_OUT = Path("./data/augur/eval")
DEFAULT_AQUILA = Path("./.arsenal/aquila.db")


PROVIDER_HELP = (
    "anthropic | openai | local (an OpenAI-compatible local server; needs --model) | "
    "workers-ai (Cloudflare Workers AI through AI Gateway; "
    "token in CF_WORKERS_AI_TOKEN or CLOUDFLARE_API_TOKEN)"
)


GATEWAY_HELP = (
    "Cloudflare AI Gateway as <account_id>/<gateway_id> or its URL (default: $AUGUR_AI_GATEWAY). "
    "Token from $CF_AIG_TOKEN."
)


def _route(prov: Provider) -> str:
    """Where the calls go: the AI Gateway's name, or direct. Printed so a gateway that was
    meant to be on but is not (an unexported variable) shows at once."""
    gw = t.cast(Gateway | None, getattr(prov, "gateway", None))
    return f"gateway:{gw.gateway_id}" if gw is not None else "direct"


def _provider(name: str, model: str | None, gateway: str | None = None) -> Provider:
    """local은 키가 없으니 키 해결(환경변수→파일→프롬프트)을 건너뛴다.

    게이트웨이를 거치면 키를 묻지 않는다: 게이트웨이가 키를 들고 있을 수 있다(BYOK).
    """
    gw = gateway_from_env(gateway)
    if not needs_api_key(name):
        api_key = ""
    elif gw is not None:
        found = key_source(name)
        api_key = found[1] if found else ""
    else:
        api_key = resolve_api_key(name)
    if gw is None:
        return provider_from_name(name, model, api_key)
    return provider_from_name(name, model, api_key, gw)


def _fail(e: Exception) -> t.NoReturn:
    typer.echo(f"error: {e}", err=True)
    raise typer.Exit(EXIT_TOOL_ERROR) from e


def _load_catalog(path: Path) -> Catalog:
    """카탈로그를 읽고, 색인 때와 지금의 sensitivity.yaml이 다르면 stderr에 한 번 경고한다."""
    cat = Catalog.load(path)
    reason = staleness(path, cat, load_overrides(Path.cwd()))
    if reason is not None:
        typer.echo(
            f"warning: {reason}; sample values may not match the current sensitivity rules."
            " re-run `augur index`",
            err=True,
        )
    return cat


def _read_tables(sources: Path | None, aquila: Path | None) -> dict[str, str]:
    if sources is not None:
        data = t.cast(dict[str, t.Any], yaml.safe_load(sources.read_text(encoding="utf-8")))
        return {str(k): str(v) for k, v in data["tables"].items()}
    db = aquila or DEFAULT_AQUILA
    if aquila is None and not db.exists():
        raise FatalError("give a SOURCES yaml, or --aquila PATH to an Aquila catalog")
    return tables_from_aquila(db)


def _pii_datasets(aquila: Path | None) -> frozenset[str]:
    """`pii=true` 태그 데이터셋. --aquila를 줬거나 기본 aquila.db가 있으면 읽는다."""
    db = aquila or DEFAULT_AQUILA
    if aquila is None and not db.exists():
        return frozenset()
    return pii_datasets_from_aquila(db)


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
    samples: Annotated[
        bool,
        typer.Option("--samples/--no-samples", help="Store categorical sample values"),
    ] = True,
) -> None:
    """Scan the Parquet sources and build the schema catalog.

    Columns are classified with ./sensitivity.yaml and Aquila `pii=true` tags; only
    categorical columns keep sample values. --no-samples stores no samples at all."""
    try:
        tables = _read_tables(sources, aquila)
        cat = build_catalog(
            tables,
            overrides=load_overrides(Path.cwd()),
            pii_datasets=_pii_datasets(aquila),
            samples=samples,
        )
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
    gateway: Annotated[str | None, typer.Option("--gateway", help=GATEWAY_HELP)] = None,
) -> None:
    """Turn a question into SQL and run it. Every call is logged to traces.jsonl."""
    try:
        cat = _load_catalog(catalog)
        prov = _provider(provider, model, gateway)
        trace, rows = ask(question, cat, prov, top_k=top_k)
        append_trace(traces, trace)
    except ArsenalError as e:
        _fail(e)
    if show_sql:
        typer.echo(f"-- route: {_route(prov)}", err=True)
        typer.echo(f"-- retrieved: {trace.retrieved_tables}\n{trace.sql}\n", err=True)
    if trace.error:
        typer.echo(f"error: {trace.error}", err=True)
        raise typer.Exit(EXIT_FAILURES)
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
    gateway: Annotated[str | None, typer.Option("--gateway", help=GATEWAY_HELP)] = None,
) -> None:
    """Run every case in the file and count the results by failure mode."""
    rid = run_id or time.strftime("%Y%m%dT%H%M%S")
    try:
        cat = _load_catalog(catalog)
        prov = _provider(provider, model, gateway)
        results = run_eval(load_cases(cases), cat, prov, top_k=top_k, run_id=rid, out_dir=out)
    except ArsenalError as e:
        _fail(e)
    summary = summarize(results)
    total = len(results)
    typer.echo(f"run_id={rid} provider={prov.name} route={_route(prov)} top_k={top_k} n={total}")
    for mode, n in summary.items():
        typer.echo(f"  {mode:<20} {n:>4}  {n / total:6.1%}")
    typer.echo(f"→ {out / (rid + '.parquet')}")


@app.command()
def report(out: Annotated[Path, typer.Option("--out")] = DEFAULT_EVAL_OUT) -> None:
    """Failure modes across all runs, for before-and-after comparison."""
    pattern = str(out / "*.parquet")
    try:
        with duckdb.connect() as con:
            con.sql(  # pyright: ignore[reportUnknownMemberType]
                f"SELECT run_id, provider, failure_mode, count(*) AS n FROM '{pattern}' "
                "GROUP BY 1,2,3 ORDER BY 1,3"
            ).show()
    except duckdb.Error as e:
        _fail(e)


@app.command()
def scorecard(
    run_id: Annotated[
        str | None, typer.Argument(help="Eval run to score (default: the latest run).")
    ] = None,
    out: Annotated[Path, typer.Option("--out")] = DEFAULT_EVAL_OUT,
    gateway: Annotated[str | None, typer.Option("--gateway", help=GATEWAY_HELP)] = None,
    gateway_logs: Annotated[
        Path | None,
        typer.Option(
            "--gateway-logs",
            help="AI Gateway logs as a JSON file, instead of reading them with "
            "$CLOUDFLARE_API_TOKEN.",
        ),
    ] = None,
    no_gateway: bool = typer.Option(
        False, "--no-gateway", help="Score from the eval results only; skip gateway logs."
    ),
    fons_audit: Annotated[
        Path | None, typer.Option("--fons-audit", help="fons audit.jsonl to add to Safety.")
    ] = None,
    since: Annotated[
        str | None, typer.Option("--since", help="Only fons audit entries at or after (ISO time).")
    ] = None,
    until: Annotated[
        str | None, typer.Option("--until", help="Only fons audit entries at or before.")
    ] = None,
    libra: Annotated[
        list[Path] | None,
        typer.Option(
            "--libra", help="`libra diff --format json` report to add as Verification. Repeatable."
        ),
    ] = None,
    as_json: bool = typer.Option(False, "--json", help="Print the scorecard as JSON."),
    min_accuracy: Annotated[
        float | None,
        typer.Option("--min-accuracy", help="Exit 1 when accuracy is below this (0 to 1)."),
    ] = None,
) -> None:
    """Accuracy, safety, cost and reliability of one eval run, from the eval results,
    Cloudflare AI Gateway logs and the fons audit record; with --libra, Verification too."""
    try:
        rid = run_id or latest_run_id(out)
        rows = load_run(out, rid)
        sources = ["eval"]
        logs = None
        if gateway_logs is not None:
            logs = read_gateway_logs(gateway_logs, rid)
        elif not no_gateway:
            gw: Gateway | None = gateway_from_env(gateway)
            if gw is not None and any(r.get("gateway_log_ids") for r in rows):
                logs = fetch_gateway_logs(gw, rid)
        if logs is not None:
            sources.append("gateway")
        entries = None
        if fons_audit is not None:
            entries = read_fons_audit(fons_audit, _iso(since, "--since"), _iso(until, "--until"))
            sources.append("fons")
        reports = read_libra_reports(libra) if libra else None
        if reports is not None:
            sources.append("libra")
        card = build(
            rows,
            gateway_logs=logs,
            fons_entries=entries,
            libra_reports=reports,
            sources=sources,
        )
    except ArsenalError as e:
        _fail(e)
    typer.echo(card.to_json() if as_json else render(card))
    if min_accuracy is not None and card.accuracy.rate < min_accuracy:
        typer.echo(
            f"accuracy {card.accuracy.rate:.1%} is below --min-accuracy {min_accuracy:.1%}",
            err=True,
        )
        raise typer.Exit(EXIT_FAILURES)


def _iso(value: str | None, flag: str) -> datetime | None:
    if value is None:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise FatalError(f"{flag} must be an ISO time such as 2026-12-08T09:00:00Z") from e
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


@auth_app.command(name="set")
def auth_set(provider: Annotated[str, typer.Argument(help="anthropic | openai")]) -> None:
    """Read a key from a hidden prompt and save it to the user config file (mode 0600)."""
    api_key = str(typer.prompt(f"{provider} API key", hide_input=True))
    try:
        path = save_credential(provider, api_key)
    except ArsenalError as e:
        _fail(e)
    typer.echo(f"saved {provider} key → {path}")


@auth_app.command(name="status")
def auth_status() -> None:
    """Show where each provider's key comes from (env, file or none) and its first 4 characters."""
    for name in ("anthropic", "openai"):
        found = key_source(name)
        if found is None:
            typer.echo(f"{name:<10} none")
        else:
            typer.echo(f"{name:<10} {found[0]:<5} {mask(found[1])}")
    typer.echo(f"file: {credentials_path()}")


@auth_app.command(name="clear")
def auth_clear(provider: Annotated[str, typer.Argument(help="anthropic | openai")]) -> None:
    """Remove a key from the config file. Environment variables are not touched."""
    try:
        removed = clear_credential(provider)
    except ArsenalError as e:
        _fail(e)
    typer.echo(f"{'cleared' if removed else 'nothing stored for'} {provider}")


if __name__ == "__main__":
    sys.exit(app())
