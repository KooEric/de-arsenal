"""PL-ADR-6: sensitive columns leave only when the spec lists them in allow_sensitive."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml
from typer.testing import CliRunner

from arsenal_core.errors import FatalError
from arsenal_core.security import Overrides, load_overrides
from pilum.cli import app
from pilum.diff import Action, DispatchPlan
from pilum.runner import review_dispatch, run_dispatch
from pilum.sensitive import (
    SENSITIVE_SAMPLE_ROWS,
    blocked_columns,
    check_sensitive,
    column_profiles,
    sensitivity_sample,
    sent_columns,
)
from pilum.spec import DestinationSpec, DispatchSpec

EMAIL_ROWS: list[dict[str, Any]] = [{"id": 1, "email": "kim@example.com"}]


def dest(**fields: Any) -> DestinationSpec:
    raw: dict[str, Any] = {"type": "http", "url": "https://api.test/x"}
    raw.update(fields)
    return DestinationSpec.model_validate(raw)


def dispatch_spec(
    *, allow_sensitive: list[str] | None = None, root: Path | None = None, **destination: Any
) -> DispatchSpec:
    raw: dict[str, Any] = {
        "name": "churn",
        "source": {"type": "parquet", "path": str((root or Path("data")) / "data" / "x")},
        "key": ["id"],
        "destination": {"type": "http", "url": "https://api.test/x", **destination},
        "retry": {"max_attempts": 1, "base_wait_seconds": 0},
    }
    if root is not None:
        raw["state_dir"] = str(root / ".arsenal")
    if allow_sensitive is not None:
        raw["safety"] = {"allow_sensitive": allow_sensitive}
    return DispatchSpec.model_validate(raw)


def write_rows(root: Path, rows: list[dict[str, Any]]) -> None:
    target = root / "data" / "x"
    target.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), target / "part-0.parquet")  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture
def cli_runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def spec_file_with_email(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)  # no sensitivity.yaml from the repo can leak in
    write_rows(tmp_path, EMAIL_ROWS)
    raw = dispatch_spec(root=tmp_path).model_dump(exclude_defaults=True)
    path = tmp_path / "d.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


# --- which columns leave ----------------------------------------------------


def test_whole_record_sends_all_columns() -> None:
    assert sent_columns(dest(body=None, text=None), ["id", "email"]) == ("id", "email")


def test_nested_body_reference_is_sent() -> None:
    d = dest(body={"user": {"contact": ["{email}"]}, "id": "{id}"})
    assert set(sent_columns(d, ["id", "email", "memo"])) == {"id", "email"}


def test_formatted_strings_url_and_delete_url_are_sent() -> None:
    d = dest(
        url="https://api.test/{region}/x",
        body=[{"label": "to {name_kr} at {phone}"}, 3, None],
        delete={"url": "https://api.test/x/{id}"},
    )
    columns = ["id", "region", "name_kr", "phone", "memo"]
    assert sent_columns(d, columns) == ("id", "region", "name_kr", "phone")


def test_slack_text_and_url_columns_are_sent() -> None:
    d = DestinationSpec.model_validate(
        {"type": "slack", "url": "https://hooks.test/{team}", "text": "hi {email}"}
    )
    assert sent_columns(d, ["team", "email", "memo"]) == ("team", "email")


def test_env_placeholders_and_headers_never_carry_record_values() -> None:
    # `${x}` is an environment variable in url/headers and stays literal in a body;
    # header values are never filled from the record.
    d = dest(
        url="https://api.test/${email}",
        headers={"X-User": "{email}"},
        body={"literal": "${email}", "id": "{id}"},
    )
    assert sent_columns(d, ["id", "email"]) == ("id",)


# --- classification ---------------------------------------------------------


def test_run_refuses_unallowed_sensitive_column() -> None:
    spec = dispatch_spec(body=None)
    with pytest.raises(FatalError) as err:
        check_sensitive(spec, EMAIL_ROWS, Overrides.empty())
    message = str(err.value)
    assert "email" in message
    assert "kim@example.com" not in message
    assert "allow_sensitive" in message and "body" in message


def test_allow_list_lets_it_through() -> None:
    spec = dispatch_spec(body=None, allow_sensitive=["email"])
    check_sensitive(spec, EMAIL_ROWS, Overrides.empty())


def test_allow_list_ignores_case() -> None:
    spec = dispatch_spec(body=None, allow_sensitive=["EMAIL"])
    assert blocked_columns(spec, EMAIL_ROWS, Overrides.empty()) == ()


def test_body_that_leaves_the_sensitive_column_out_passes() -> None:
    spec = dispatch_spec(body={"id": "{id}"})
    assert blocked_columns(spec, EMAIL_ROWS, Overrides.empty()) == ()


def test_nested_body_reference_to_sensitive_column_is_refused() -> None:
    spec = dispatch_spec(body={"user": [{"to": "{email}"}]})
    assert blocked_columns(spec, EMAIL_ROWS, Overrides.empty()) == ("email",)


def test_pii_value_under_a_harmless_name_is_refused() -> None:
    rows = [{"id": 1, "memo": "call 010-1234-5678"}, {"id": 2, "memo": None}]
    spec = dispatch_spec()
    with pytest.raises(FatalError) as err:
        check_sensitive(spec, rows, Overrides.empty())
    assert "memo" in str(err.value) and "010-1234-5678" not in str(err.value)


def test_nested_values_are_classified_without_error() -> None:
    rows = [{"id": 1, "payload": {"to": ["kim@example.com"]}}, {"id": 2, "payload": [1, 2]}]
    assert blocked_columns(dispatch_spec(), rows, Overrides.empty()) == ("payload",)


def test_overrides_use_the_spec_name_as_dataset(tmp_path: Path) -> None:
    (tmp_path / "sensitivity.yaml").write_text(
        "columns:\n  churn.email: plain\n  '*.region': sensitive\n", encoding="utf-8"
    )
    rows = [{"id": 1, "email": "kim@example.com", "region": "seoul"}]
    overrides = load_overrides(tmp_path)
    assert blocked_columns(dispatch_spec(), rows, overrides) == ("region",)


def test_boolean_column_with_a_sensitive_name_is_plain() -> None:
    rows = [{"id": 1, "has_email": True}, {"id": 2, "has_email": False}]
    assert blocked_columns(dispatch_spec(), rows, Overrides.empty()) == ()


def test_profiles_count_non_null_values_over_the_sample_only() -> None:
    rows = [{"id": i, "tier": "gold" if i % 2 else None} for i in range(SENSITIVE_SAMPLE_ROWS + 50)]
    sample = sensitivity_sample(DispatchPlan(), rows)
    profiles = {profile.name: profile for profile in column_profiles(sample, ["id", "tier"])}
    tier, ident = profiles["tier"], profiles["id"]
    assert (tier.dtype, tier.row_count, tier.distinct_count, tier.min_value_count) == (
        "VARCHAR",
        SENSITIVE_SAMPLE_ROWS // 2,
        1,
        SENSITIVE_SAMPLE_ROWS // 2,
    )
    assert ident.dtype == "BIGINT" and ident.row_count == SENSITIVE_SAMPLE_ROWS


def test_empty_source_still_checks_key_columns_by_name() -> None:
    spec = DispatchSpec.model_validate(
        {
            "name": "churn",
            "source": {"type": "parquet", "path": "data/x"},
            "key": ["email"],
            "mode": "mirror",
            "destination": {
                "type": "http",
                "url": "https://api.test/x",
                "body": {"k": "{email}"},
                "delete": {"url": "https://api.test/x/{email}"},
            },
        }
    )
    assert blocked_columns(spec, [], Overrides.empty()) == ("email",)


# --- wiring -----------------------------------------------------------------


def test_run_refuses_before_any_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    write_rows(tmp_path, EMAIL_ROWS)
    requests: list[httpx.Request] = []
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))
    )
    with pytest.raises(FatalError, match="email"):
        run_dispatch(dispatch_spec(root=tmp_path), client=client)
    assert requests == []

    allowed = dispatch_spec(root=tmp_path, allow_sensitive=["email"])
    assert run_dispatch(allowed, client=client).inserted == 1
    assert len(requests) == 1


def test_plan_warns_instead_of_refusing(cli_runner: CliRunner, spec_file_with_email: Path) -> None:
    result = cli_runner.invoke(app, ["plan", str(spec_file_with_email)])
    assert result.exit_code == 0
    assert "email" in result.output
    assert "kim@example.com" not in result.output
    assert json.loads(result.stdout)["insert"] == 1


def test_cli_run_refuses_with_one_line(cli_runner: CliRunner, spec_file_with_email: Path) -> None:
    result = cli_runner.invoke(app, ["run", str(spec_file_with_email)])
    assert result.exit_code == 2
    assert "allow_sensitive" in result.output and "kim@example.com" not in result.output


def test_profiles_infer_dates_and_survive_values_json_cannot_hold() -> None:
    rows: list[dict[str, Any]] = [
        {"at": datetime(2026, 1, 1, 9, 0), "on": date(2026, 1, 1), "x": float("nan")},
        {"at": None, "on": date(2026, 1, 2), "x": object()},
    ]
    profiles = {profile.name: profile for profile in column_profiles(rows, ["at", "on", "x"])}
    assert (profiles["at"].dtype, profiles["on"].dtype) == ("TIMESTAMP", "DATE")
    assert profiles["x"].dtype == "VARCHAR" and profiles["x"].distinct_count == 2


def _action(kind: Any, record: dict[str, Any]) -> Action:
    return Action(
        kind=kind,
        record_key=json.dumps({"id": record["id"]}),
        content_hash=None if kind == "delete" else "h",
        dispatch_id=f"d{record['id']}",
        record=record,
    )


def test_sample_takes_records_being_sent_first_then_fills_from_the_head() -> None:
    rows = [{"id": i} for i in range(SENSITIVE_SAMPLE_ROWS + 10)]
    tail = rows[-3:]
    plan = DispatchPlan(
        actions=[*(_action("update", row) for row in tail), _action("delete", {"id": -1})]
    )
    sample = sensitivity_sample(plan, rows)
    assert len(sample) == SENSITIVE_SAMPLE_ROWS
    assert list(sample[:3]) == tail  # sent records lead; the delete's key-only record is not a row
    assert [row["id"] for row in sample[3:6]] == [0, 1, 2]
    assert len({id(row) for row in sample}) == len(sample)  # no record twice


def test_sample_is_capped_when_more_records_are_sent_than_the_limit() -> None:
    rows = [{"id": i} for i in range(SENSITIVE_SAMPLE_ROWS + 10)]
    plan = DispatchPlan(actions=[_action("insert", row) for row in rows])
    assert list(sensitivity_sample(plan, rows)) == rows[:SENSITIVE_SAMPLE_ROWS]


def test_a_pii_record_appended_after_a_clean_head_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    clean = [{"id": i, "memo": "note"} for i in range(SENSITIVE_SAMPLE_ROWS)]
    write_rows(tmp_path, clean)
    requests: list[httpx.Request] = []
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))
    )
    spec = dispatch_spec(root=tmp_path)
    assert run_dispatch(spec, client=client).inserted == SENSITIVE_SAMPLE_ROWS

    leaked = {"id": SENSITIVE_SAMPLE_ROWS, "memo": "kim@example.com 010-1234-5678"}
    write_rows(tmp_path, [*clean, leaked])
    _, blocked = review_dispatch(spec, Overrides.empty())
    assert blocked == ("memo",)
    with pytest.raises(FatalError, match="memo") as err:
        run_dispatch(spec, client=client)
    assert "kim@example.com" not in str(err.value)
    assert len(requests) == SENSITIVE_SAMPLE_ROWS
