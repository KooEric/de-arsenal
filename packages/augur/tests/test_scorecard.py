"""augur scorecard — eval 결과 + 게이트웨이 로그 + fons 감사 기록을 네 축으로."""

import json
import typing as t
from pathlib import Path

import httpx
import pytest
import respx
from httpx import Response
from typer.testing import CliRunner

import augur.cli as cli
from arsenal_core.errors import FatalError
from augur.catalog import Catalog
from augur.evaluate import load_cases, run_eval
from augur.gateway import Gateway
from augur.llm import Completion
from augur.scorecard import build, fetch_gateway_logs, load_run, read_fons_audit, render, usd

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.yaml"
runner = CliRunner()


class LoggedOracle:
    """골든을 그대로 답하고, 게이트웨이를 거친 것처럼 로그 id를 붙인다."""

    name = "anthropic"

    def __init__(self, answers: dict[str, str]) -> None:
        self.answers = answers
        self.calls = 0

    def complete(self, system: str, user: str) -> Completion:
        self.calls += 1
        text = next((sql for q, sql in self.answers.items() if q in user), "SELECT 1")
        return Completion(text, "claude-sonnet-5-5", 100, 10, f"log-{self.calls}")


@pytest.fixture
def run_dir(catalog: Catalog, data_dir: Path, tmp_path: Path) -> Path:
    cases = tuple(
        c.model_copy(update={"golden_sql": c.golden_sql.replace("./data", str(data_dir))})
        for c in load_cases(CASES)
    )
    oracle = LoggedOracle({c.question: c.golden_sql for c in cases})
    out = tmp_path / "eval"
    run_eval(cases, catalog, oracle, run_id="r1", out_dir=out)  # pyright: ignore[reportArgumentType]
    return out


def _logs(n: int, *, run_id: str = "r1", fail_first: bool = False) -> list[dict[str, object]]:
    logs: list[dict[str, object]] = []
    for i in range(n):
        failed = fail_first and i == 0
        logs.append(
            {
                "id": f"log-{i + 1}",
                "success": not failed,
                "status_code": 529 if failed else 200,
                "cost": 0.001,
                "duration": 400 + i,
                "cached": False,
                "metadata": json.dumps({"app": "augur", "run_id": run_id, "case_id": f"c{i}"}),
            }
        )
    return logs


def test_eval_results_carry_gateway_ids_and_answerable(run_dir: Path) -> None:
    rows = load_run(run_dir, "r1")
    assert all(r["gateway_log_ids"].startswith("log-") for r in rows)
    assert any(not r["answerable"] for r in rows)


def test_scorecard_from_eval_only(run_dir: Path) -> None:
    rows = load_run(run_dir, "r1")
    card = build(rows)
    assert card.accuracy.cases == len(rows)
    assert 0 < card.accuracy.rate <= 1
    assert card.safety.unanswerable_cases > 0
    assert card.cost.usd is None and card.reliability.gateway_requests is None
    text = render(card)
    for axis in ("Accuracy", "Safety", "Cost", "Reliability"):
        assert axis in text
    assert "cost unknown" in text


def test_scorecard_adds_gateway_cost_and_reliability(run_dir: Path) -> None:
    rows = load_run(run_dir, "r1")
    card = build(rows, gateway_logs=_logs(4, fail_first=True), sources=["eval", "gateway"])
    assert card.cost.usd == pytest.approx(0.004)
    assert card.cost.usd_per_case == pytest.approx(0.004 / len(rows))
    assert card.reliability.gateway_requests == 4
    assert card.reliability.gateway_success_rate == pytest.approx(0.75)
    assert card.reliability.gateway_status_codes == {"200": 3, "529": 1}
    assert card.reliability.retried_cases == 1


def test_fons_audit_window_and_refusals(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    path = tmp_path / "audit.jsonl"
    entries = [
        {"time": "2026-12-08T08:00:00Z", "outcome": "ok"},
        {"time": "2026-12-08T09:00:00+00:00", "outcome": "refused", "reason": "deny pii"},
        {"time": "2026-12-08T09:05:00Z", "outcome": "error", "reason": "timeout"},
        {"time": "2026-12-08T09:10:00Z", "outcome": "ok"},
    ]
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n{broken\n", encoding="utf-8")
    got = read_fons_audit(path, datetime(2026, 12, 8, 8, 30, tzinfo=UTC), None)
    assert len(got) == 3
    rows = [
        {
            "run_id": "r",
            "provider": "p",
            "model": "m",
            "failure_mode": "CORRECT",
            "answerable": True,
            "input_tokens": 1,
            "output_tokens": 1,
            "latency_ms": 5,
            "repair_attempts": 0,
        }
    ]
    card = build(rows, fons_entries=got)
    s = card.safety
    assert (s.fons_queries, s.fons_refused, s.fons_errors) == (3, 1, 1)
    assert card.safety.fons_refusal_reasons == {"deny pii": 1}
    with pytest.raises(FatalError, match="not found"):
        read_fons_audit(tmp_path / "nope.jsonl", None, None)


@respx.mock
def test_fetch_gateway_logs_pages_and_keeps_this_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-api")
    url = "https://api.cloudflare.com/client/v4/accounts/acc/ai-gateway/gateways/gw/logs"
    page1 = _logs(50)
    page2 = _logs(3) + _logs(2, run_id="other")
    route = respx.get(url).mock(
        side_effect=[Response(200, json={"result": page1}), Response(200, json={"result": page2})]
    )
    logs = fetch_gateway_logs(Gateway("acc", "gw"), "r1")
    assert len(logs) == 53
    assert route.call_count == 2
    req = t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]
    assert req.headers["authorization"] == "Bearer cf-api"
    assert req.url.params["search"] == "r1"


def test_fetch_gateway_logs_needs_api_token() -> None:
    with pytest.raises(FatalError, match="CLOUDFLARE_API_TOKEN"):
        fetch_gateway_logs(Gateway("acc", "gw"), "r1")


def test_scorecard_cli(run_dir: Path, tmp_path: Path) -> None:
    logs = tmp_path / "logs.json"
    logs.write_text(json.dumps({"result": _logs(3)}), encoding="utf-8")
    audit = tmp_path / "audit.jsonl"
    audit.write_text(
        json.dumps({"time": "2026-12-08T09:00:00Z", "outcome": "refused", "reason": "deny"}) + "\n",
        encoding="utf-8",
    )
    args = ["scorecard", "r1", "--out", str(run_dir), "--gateway-logs", str(logs)]
    result = runner.invoke(cli.app, [*args, "--fons-audit", str(audit), "--since", "2026-12-08"])
    assert result.exit_code == 0, result.output
    assert "sources=eval+gateway+fons" in result.output
    assert "1 refused by policy" in result.output

    result = runner.invoke(cli.app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["cost"]["usd"] == pytest.approx(0.003)

    result = runner.invoke(cli.app, [*args, "--min-accuracy", "1.01"])
    assert result.exit_code == cli.EXIT_FAILURES


def test_scorecard_cli_defaults_to_latest_run_and_skips_gateway_without_config(
    run_dir: Path,
) -> None:
    result = runner.invoke(cli.app, ["scorecard", "--out", str(run_dir)])
    assert result.exit_code == 0, result.output
    assert "run_id=r1" in result.output and "sources=eval\n" in result.output


def test_scorecard_cli_reports_missing_run(tmp_path: Path) -> None:
    result = runner.invoke(cli.app, ["scorecard", "nope", "--out", str(tmp_path)])
    assert result.exit_code == cli.EXIT_TOOL_ERROR
    result = runner.invoke(
        cli.app, ["scorecard", "--out", str(tmp_path), "--fons-audit", "x", "--since", "bad"]
    )
    assert result.exit_code == cli.EXIT_TOOL_ERROR


def _libra(path: Path, *, failed: list[str], rows_delta: int, verified: bool = True) -> Path:
    path.write_text(
        json.dumps(
            {
                "engine": "duckdb",
                "verified": verified,
                "metrics": {
                    "rows_delta": rows_delta,
                    "dup_keys": 1 if failed else 0,
                    "columns_added": 1,
                    "columns_removed": 0,
                    "columns_retyped": 0,
                },
                "failed": failed,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_scorecard_adds_libra_verification(run_dir: Path, tmp_path: Path) -> None:
    ok = _libra(tmp_path / "ok.json", failed=[], rows_delta=-3)
    bad = _libra(tmp_path / "bad.json", failed=["dup_keys>0"], rows_delta=10, verified=False)
    args = ["scorecard", "r1", "--out", str(run_dir), "--libra", str(ok), "--libra", str(bad)]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "sources=eval+libra" in result.output
    assert "Verification 1/2 libra diffs pass, rows delta +7" in result.output
    assert "failed     dup_keys>0" in result.output
    assert "1 on an engine not yet verified" in result.output
    data = json.loads(runner.invoke(cli.app, [*args, "--json"]).output)
    assert data["verification"]["schema_changes"] == 2


def test_scorecard_rejects_a_file_that_is_not_a_libra_report(run_dir: Path, tmp_path: Path) -> None:
    junk = tmp_path / "junk.json"
    junk.write_text("{}", encoding="utf-8")
    result = runner.invoke(cli.app, ["scorecard", "--out", str(run_dir), "--libra", str(junk)])
    assert result.exit_code == cli.EXIT_TOOL_ERROR


def test_usd_keeps_cheap_runs_readable() -> None:
    assert usd(0.0761) == "$0.0761"
    assert usd(0.00124) == "$0.00124"
    assert usd(0.0000295) == "$0.0000295"
    assert usd(0) == "$0.0000"
