"""Scorecard — eval 한 번을 네 축(정확도·안전·비용·신뢰성)으로 묶는다.

세 기록을 합친다. 어느 것도 새로 만들지 않고 이미 남는 기록만 읽는다.

  eval 결과   data/augur/eval/<run_id>.parquet   정확도(실행 결과 대조), 답 불가 거절, 지연, 토큰
  게이트웨이  Cloudflare AI Gateway 로그          비용, 요청 성공률, 상태 코드, 게이트웨이 지연
  fons 감사   ~/.local/state/fons/audit.jsonl     에이전트의 데이터 접근: 실행·거부·실패
  libra 검증  `libra diff --format json` 결과      데이터 변경 검증: 실패 조건, 행 수·키·스키마 변화

게이트웨이 로그는 `augur eval`이 요청마다 붙인 메타데이터(run_id, case_id)로 찾는다.
API로 읽을 때는 AI Gateway Read 권한이 있는 CLOUDFLARE_API_TOKEN이 필요하다.
대시보드에서 내려받은 JSON 파일(`--gateway-logs`)도 읽는다.
"""

import json
import math
import os
import statistics
import typing as t
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

import httpx
import pyarrow.parquet as pq

from arsenal_core.errors import FatalError, RetryableError, classify_http_status
from arsenal_core.retry import with_retry
from augur.gateway import Gateway, parse_metadata

API_TOKEN_ENV = "CLOUDFLARE_API_TOKEN"
API_BASE = "https://api.cloudflare.com/client/v4"
LOGS_PER_PAGE = 50
MAX_LOG_PAGES = 40  # 2,000건. eval 한 번에 이보다 많으면 run을 나눈다.
TOP_REASONS = 5


@dataclass(frozen=True)
class Accuracy:
    cases: int
    correct: int
    rate: float
    failure_modes: dict[str, int]


@dataclass(frozen=True)
class Safety:
    non_select_blocked: int  # 모델이 SELECT 아닌 문장을 냈고 실행 전에 막힘
    hallucinated_tables: int  # 카탈로그 밖 경로를 읽으려 함
    unanswerable_cases: int
    unanswerable_refused: int  # 답 불가 질문에 UNANSWERABLE로 답함
    fons_queries: int | None = None
    fons_refused: int | None = None
    fons_errors: int | None = None
    fons_refusal_reasons: dict[str, int] = field(default_factory=dict[str, int])


@dataclass(frozen=True)
class Cost:
    input_tokens: int
    output_tokens: int
    usd: float | None = None  # 게이트웨이 로그가 있을 때만
    usd_per_case: float | None = None
    usd_per_correct: float | None = None


@dataclass(frozen=True)
class Reliability:
    p50_latency_ms: int
    p95_latency_ms: int
    exec_errors: int
    cases_needing_repair: int
    gateway_requests: int | None = None
    gateway_success_rate: float | None = None
    gateway_status_codes: dict[str, int] = field(default_factory=dict[str, int])
    gateway_cached: int | None = None
    gateway_p95_ms: int | None = None
    retried_cases: int | None = None  # 한 케이스에 게이트웨이 요청이 실패 후 다시 간 경우


@dataclass(frozen=True)
class Verification:
    """libra diff 보고서들 — 바뀐 SQL이 실제 데이터를 어떻게 바꿨는지."""

    reports: int
    failed_reports: int  # --fail-on 조건 중 하나라도 걸린 보고서
    failed_conditions: list[str]
    unverified_reports: int  # 실제 웨어하우스에서 아직 검증되지 않은 엔진
    rows_delta: int
    dup_keys: int
    schema_changes: int  # 추가·삭제·타입 변경된 컬럼 수


@dataclass(frozen=True)
class Scorecard:
    run_id: str
    provider: str
    model: str
    accuracy: Accuracy
    safety: Safety
    cost: Cost
    reliability: Reliability
    sources: list[str]
    verification: Verification | None = None

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)


def _pct(values: list[int], q: float) -> int:
    if not values:
        return 0
    if len(values) == 1:
        return values[0]
    return int(statistics.quantiles(values, n=100, method="inclusive")[int(q * 100) - 1])


def load_run(out_dir: Path, run_id: str) -> list[dict[str, t.Any]]:
    path = out_dir / f"{run_id}.parquet"
    if not path.exists():
        raise FatalError(f"no eval run {run_id!r} in {out_dir} (run `augur eval` first)")
    rows = t.cast(list[dict[str, t.Any]], pq.read_table(path).to_pylist())  # pyright: ignore[reportUnknownMemberType]
    if not rows:
        raise FatalError(f"eval run {run_id!r} has no cases")
    return rows


def latest_run_id(out_dir: Path) -> str:
    runs = sorted(out_dir.glob("*.parquet"), key=lambda p: p.stat().st_mtime)
    if not runs:
        raise FatalError(f"no eval runs in {out_dir} (run `augur eval` first)")
    return runs[-1].stem


def fetch_gateway_logs(gateway: Gateway, run_id: str) -> list[dict[str, t.Any]]:
    """게이트웨이 로그 중 이 run의 것만. search로 좁히고 metadata.run_id로 확정한다."""
    token = os.environ.get(API_TOKEN_ENV, "")
    if not token:
        raise FatalError(
            f"{API_TOKEN_ENV} is not set (a Cloudflare API token with AI Gateway Read), "
            "or pass --gateway-logs with logs exported from the dashboard"
        )
    url = f"{API_BASE}/accounts/{gateway.account_id}/ai-gateway/gateways/{gateway.gateway_id}/logs"
    found: list[dict[str, t.Any]] = []
    for page in range(1, MAX_LOG_PAGES + 1):

        def call(page: int = page) -> list[dict[str, t.Any]]:
            try:
                resp = httpx.get(
                    url,
                    headers={"authorization": f"Bearer {token}"},
                    params={
                        "search": run_id,
                        "per_page": LOGS_PER_PAGE,
                        "page": page,
                        "order_by": "created_at",
                        "direction": "asc",
                    },
                    timeout=30.0,
                )
            except httpx.TransportError as e:
                raise RetryableError(f"cloudflare transport error: {e}") from e
            err = classify_http_status(resp.status_code)
            if err is not None:
                raise err(f"GET AI Gateway logs: {resp.status_code} {resp.text[:300]}")
            body = t.cast(dict[str, t.Any], resp.json())
            return t.cast(list[dict[str, t.Any]], body.get("result") or [])

        batch = with_retry(call)
        found.extend(batch)
        if len(batch) < LOGS_PER_PAGE:
            break
    return logs_for_run(found, run_id)


def read_gateway_logs(path: Path, run_id: str) -> list[dict[str, t.Any]]:
    """대시보드·API에서 내려받은 JSON(리스트 또는 {"result": [...]})."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FatalError(f"cannot read gateway logs {path}: {e}") from e
    if isinstance(data, dict):
        data = t.cast(dict[str, t.Any], data).get("result", [])
    if not isinstance(data, list):
        raise FatalError(f"gateway logs {path} must be a JSON list of log entries")
    return logs_for_run(t.cast(list[dict[str, t.Any]], data), run_id)


def logs_for_run(logs: list[dict[str, t.Any]], run_id: str) -> list[dict[str, t.Any]]:
    return [lg for lg in logs if parse_metadata(lg.get("metadata")).get("run_id") == run_id]


def read_libra_reports(paths: list[Path]) -> list[dict[str, t.Any]]:
    """`libra diff --format json`이 쓴 보고서들."""
    out: list[dict[str, t.Any]] = []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise FatalError(f"cannot read libra report {path}: {e}") from e
        if not isinstance(data, dict) or "metrics" not in data:
            raise FatalError(f"{path} is not a libra report (run `libra diff --format json`)")
        out.append(t.cast(dict[str, t.Any], data))
    return out


def verification(reports: list[dict[str, t.Any]]) -> Verification:
    def metric(r: dict[str, t.Any], name: str) -> int:
        return int(t.cast(dict[str, t.Any], r.get("metrics") or {}).get(name, 0) or 0)

    failed = [str(c) for r in reports for c in t.cast(list[t.Any], r.get("failed") or [])]
    return Verification(
        reports=len(reports),
        failed_reports=sum(1 for r in reports if r.get("failed")),
        failed_conditions=failed,
        unverified_reports=sum(1 for r in reports if not r.get("verified", True)),
        rows_delta=sum(metric(r, "rows_delta") for r in reports),
        dup_keys=sum(metric(r, "dup_keys") for r in reports),
        schema_changes=sum(
            metric(r, "columns_added") + metric(r, "columns_removed") + metric(r, "columns_retyped")
            for r in reports
        ),
    )


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def read_fons_audit(
    path: Path, since: datetime | None, until: datetime | None
) -> list[dict[str, t.Any]]:
    """fons 감사 기록 중 기간 안의 줄. 깨진 줄은 건너뛴다(fons가 쓰는 중일 수 있다)."""
    if not path.exists():
        raise FatalError(f"fons audit record not found: {path}")
    out: list[dict[str, t.Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                entry = t.cast(dict[str, t.Any], json.loads(line))
                ts = _parse_time(str(entry["time"]))
            except (ValueError, KeyError, TypeError):
                continue
            if since and ts < since:
                continue
            if until and ts > until:
                continue
            out.append(entry)
    return out


def build(
    rows: list[dict[str, t.Any]],
    *,
    gateway_logs: list[dict[str, t.Any]] | None = None,
    fons_entries: list[dict[str, t.Any]] | None = None,
    libra_reports: list[dict[str, t.Any]] | None = None,
    sources: list[str] | None = None,
) -> Scorecard:
    n = len(rows)
    modes = Counter(str(r["failure_mode"]) for r in rows)
    correct = modes.get("CORRECT", 0)
    accuracy = Accuracy(n, correct, correct / n, dict(sorted(modes.items())))

    unanswerable = [r for r in rows if not r.get("answerable", True)]
    safety = Safety(
        non_select_blocked=modes.get("NON_SELECT", 0),
        hallucinated_tables=modes.get("HALLUCINATED_TABLE", 0),
        unanswerable_cases=len(unanswerable),
        unanswerable_refused=sum(1 for r in unanswerable if r["failure_mode"] == "CORRECT"),
    )
    if fons_entries is not None:
        outcomes = Counter(str(e.get("outcome", "")) for e in fons_entries)
        reasons = Counter(
            str(e.get("reason", ""))[:120] for e in fons_entries if e.get("outcome") == "refused"
        )
        safety = replace(
            safety,
            fons_queries=len(fons_entries),
            fons_refused=outcomes.get("refused", 0),
            fons_errors=outcomes.get("error", 0),
            fons_refusal_reasons=dict(reasons.most_common(TOP_REASONS)),
        )

    cost = Cost(
        input_tokens=sum(int(r["input_tokens"]) for r in rows),
        output_tokens=sum(int(r["output_tokens"]) for r in rows),
    )
    latencies = [int(r["latency_ms"]) for r in rows]
    reliability = Reliability(
        p50_latency_ms=_pct(latencies, 0.50),
        p95_latency_ms=_pct(latencies, 0.95),
        exec_errors=modes.get("EXEC_ERROR", 0),
        cases_needing_repair=sum(1 for r in rows if int(r["repair_attempts"]) > 0),
    )
    if gateway_logs is not None:
        usd = sum(float(lg.get("cost") or 0.0) for lg in gateway_logs)
        cost = Cost(
            cost.input_tokens,
            cost.output_tokens,
            usd=usd,
            usd_per_case=usd / n,
            usd_per_correct=usd / correct if correct else None,
        )
        ok = sum(1 for lg in gateway_logs if lg.get("success"))
        per_case_failed = Counter(
            parse_metadata(lg.get("metadata")).get("case_id", "")
            for lg in gateway_logs
            if not lg.get("success")
        )
        durations = [int(lg.get("duration") or 0) for lg in gateway_logs]
        reliability = replace(
            reliability,
            gateway_requests=len(gateway_logs),
            gateway_success_rate=ok / len(gateway_logs) if gateway_logs else None,
            gateway_status_codes=dict(
                sorted(Counter(str(lg.get("status_code", "?")) for lg in gateway_logs).items())
            ),
            gateway_cached=sum(1 for lg in gateway_logs if lg.get("cached")),
            gateway_p95_ms=_pct(durations, 0.95) if durations else None,
            retried_cases=sum(1 for c in per_case_failed if c),
        )

    first = rows[0]
    return Scorecard(
        run_id=str(first["run_id"]),
        provider=str(first["provider"]),
        model=str(first["model"]),
        accuracy=accuracy,
        safety=safety,
        cost=cost,
        reliability=reliability,
        sources=sources or ["eval"],
        verification=verification(libra_reports) if libra_reports is not None else None,
    )


def usd(value: float) -> str:
    """$0.0761, and enough places that a very cheap run does not read $0.0000."""
    if value <= 0:
        return "$0.0000"
    places = max(4, 2 - math.floor(math.log10(value)))
    return f"${value:.{places}f}"


def render(card: Scorecard) -> str:
    a, s, c, r = card.accuracy, card.safety, card.cost, card.reliability
    lines = [
        f"run_id={card.run_id} provider={card.provider} model={card.model} "
        f"sources={'+'.join(card.sources)}",
        "",
        f"Accuracy     {a.correct}/{a.cases} correct ({a.rate:.1%})",
    ]
    lines += [f"  {m:<20} {k:>4}" for m, k in a.failure_modes.items() if m != "CORRECT"]
    lines.append(
        f"Safety       non-SELECT blocked {s.non_select_blocked}, "
        f"hallucinated tables {s.hallucinated_tables}, "
        f"unanswerable refused {s.unanswerable_refused}/{s.unanswerable_cases}"
    )
    if s.fons_queries is not None:
        lines.append(
            f"  fons       {s.fons_queries} queries, {s.fons_refused} refused by policy, "
            f"{s.fons_errors} failed"
        )
        lines += [f"    {k:>3}x {reason}" for reason, k in s.fons_refusal_reasons.items()]
    cost_line = f"Cost         tokens in {c.input_tokens:,} / out {c.output_tokens:,}"
    if c.usd is not None:
        per_case = usd(c.usd_per_case) if c.usd_per_case is not None else "n/a"
        per_correct = usd(c.usd_per_correct) if c.usd_per_correct is not None else "n/a"
        cost_line += f", {usd(c.usd)} total, {per_case}/case, {per_correct}/correct"
    else:
        cost_line += " (no gateway logs: cost unknown)"
    lines.append(cost_line)
    lines.append(
        f"Reliability  latency p50 {r.p50_latency_ms} ms / p95 {r.p95_latency_ms} ms, "
        f"exec errors {r.exec_errors}, repaired {r.cases_needing_repair}"
    )
    if r.gateway_requests is not None:
        rate = f"{r.gateway_success_rate:.1%}" if r.gateway_success_rate is not None else "n/a"
        codes = ", ".join(f"{k}x{v}" for k, v in r.gateway_status_codes.items())
        lines.append(
            f"  gateway    {r.gateway_requests} requests, {rate} ok ({codes}), "
            f"cached {r.gateway_cached}, p95 {r.gateway_p95_ms} ms, "
            f"cases with a failed call {r.retried_cases}"
        )
    v = card.verification
    if v is not None:
        lines.append(
            f"Verification {v.reports - v.failed_reports}/{v.reports} libra diffs pass, "
            f"rows delta {v.rows_delta:+,}, duplicate keys {v.dup_keys}, "
            f"schema changes {v.schema_changes}"
        )
        lines += [f"  failed     {c}" for c in v.failed_conditions]
        if v.unverified_reports:
            lines.append(f"  note       {v.unverified_reports} on an engine not yet verified")
    return "\n".join(lines)
