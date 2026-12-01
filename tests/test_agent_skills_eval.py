"""evals/agent_skills — the cross-model harness scores agents without an LLM judge.

The grader must pass each scenario's oracle project and name the right failure mode for
broken ones; the drivers must recover shell commands and exit codes from both scaffolds.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evals.agent_skills.analysis import analyze, tools_in  # noqa: E402
from evals.agent_skills.drivers import (  # noqa: E402
    AgentRun,
    Command,
    ModelSpec,
    parse_claude_stream,
    run_openai_chat,
)
from evals.agent_skills.grade import clean_copy, grade, rows_equal  # noqa: E402
from evals.agent_skills.run import load_models, render_matrix  # noqa: E402
from evals.agent_skills.scenario import load_scenarios  # noqa: E402

SCENARIOS = {s.id: s for s in load_scenarios()}


def _oracle(scenario_id: str, tmp_path: Path) -> Path:
    s = SCENARIOS[scenario_id]
    ws = tmp_path / "ws"
    shutil.copytree(s.root / "oracle", ws)
    shutil.copytree(s.input_dir, ws / "input")
    return ws


@pytest.mark.parametrize("scenario_id", sorted(SCENARIOS))
def test_oracle_project_grades_correct(scenario_id: str, tmp_path: Path) -> None:
    result = grade(SCENARIOS[scenario_id], _oracle(scenario_id, tmp_path), tmp_path / "g")
    assert result.failure_mode == "CORRECT", result.detail


def test_missing_dedup_is_key_not_unique(tmp_path: Path) -> None:
    ws = _oracle("merge-dedupe", tmp_path)
    spec = ws / "transform.yaml"
    spec.write_text(spec.read_text().replace("  - dedup: [order_id]\n", ""))
    assert grade(SCENARIOS["merge-dedupe"], ws, tmp_path / "g").failure_mode == "KEY_NOT_UNIQUE"


def test_cancelled_rows_kept_is_wrong_result(tmp_path: Path) -> None:
    ws = _oracle("monthly-sales", tmp_path)
    spec = ws / "transform.yaml"
    spec.write_text(spec.read_text().replace("  - filter: \"status <> 'cancelled'\"\n", ""))
    assert grade(SCENARIOS["monthly-sales"], ws, tmp_path / "g").failure_mode == "WRONG_RESULT"


def test_wrong_encoding_fails(tmp_path: Path) -> None:
    ws = _oracle("korean-cp949", tmp_path)
    spec = ws / "collect.yaml"
    spec.write_text(spec.read_text().replace("  encoding: cp949\n", ""))
    mode = grade(SCENARIOS["korean-cp949"], ws, tmp_path / "g").failure_mode
    assert mode in {"RUN_FAILED", "MISSING_COLUMNS", "WRONG_RESULT"}


def test_hand_written_parquet_without_pipeline_is_not_trusted(tmp_path: Path) -> None:
    ws = _oracle("merge-dedupe", tmp_path)
    (ws / "arsenal.yaml").write_text("name: x\npipelines: []\ntransforms: []\n")
    (ws / "data/clean").mkdir(parents=True)
    (ws / "data/clean/part-0.parquet").write_bytes(b"agent wrote this by hand")
    assert grade(SCENARIOS["merge-dedupe"], ws, tmp_path / "g").failure_mode == "NO_OUTPUT"


def test_no_project(tmp_path: Path) -> None:
    assert grade(SCENARIOS["merge-dedupe"], tmp_path, tmp_path / "g").failure_mode == "NO_PROJECT"


def test_clean_copy_drops_outputs_and_state(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".arsenal").mkdir(parents=True)
    (ws / "data/raw/.raw.writers").mkdir(parents=True)
    (ws / "data/raw/a.parquet").write_bytes(b"x")
    (ws / "input").mkdir()
    (ws / "input/a.csv").write_text("a\n1\n")
    out = clean_copy(ws, tmp_path / "copy")
    assert (out / "input/a.csv").exists()
    assert not (out / ".arsenal").exists()
    assert not list(out.glob("**/*.parquet"))
    assert not (out / "data/raw/.raw.writers").exists()


def test_rows_equal_ignores_order_and_decimal_type() -> None:
    from decimal import Decimal

    assert rows_equal([(1, Decimal("2.5")), (2, 3.0)], [(2, 3.0), (1, 2.5)])
    assert not rows_equal([(1, 2)], [(1, 3)])


def test_tools_in_finds_cli_calls_in_compound_commands() -> None:
    cmd = "cd demo && FOO=1 uv run gladius compile t.yaml | head; arsenal check\nls"
    assert tools_in(cmd) == ["gladius", "arsenal"]


def test_analyze_maps_usage_errors_to_guides() -> None:
    run = AgentRun(
        commands=(
            Command("gladius compil t.yaml", 2, "Usage: gladius ...\nError: No such command"),
            Command("arsenal run", 0, "ok"),
            Command("cat .agents/skills/de-arsenal/references/transform.md", 0, ""),
        ),
        reads=("/x/.agents/skills/de-arsenal/references/ingest.md",),
    )
    result = analyze(run, ("start", "ingest", "transform"))
    assert result.tool_calls == 2
    assert [(e.tool, e.guide) for e in result.invocation_errors] == [("gladius", "transform")]
    assert result.guides_read == ("ingest", "transform")
    assert result.missed_guides == ("start",)


def test_parse_claude_stream_recovers_commands_and_cost() -> None:
    events = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "a",
                        "name": "Bash",
                        "input": {"command": "arsenal chek"},
                    },
                    {
                        "type": "tool_use",
                        "id": "b",
                        "name": "Read",
                        "input": {"file_path": "AGENTS.md"},
                    },
                ]
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "a",
                        "is_error": True,
                        "content": "Exit code 2\nError: No such command 'chek'.",
                    },
                ]
            },
        },
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "total_cost_usd": 0.12,
            "num_turns": 3,
            "result": "done",
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5},
        },
    ]
    run = parse_claude_stream(["noise", *(json.dumps(e) for e in events)])
    assert run.commands == (
        Command("arsenal chek", 2, "Exit code 2\nError: No such command 'chek'."),
    )
    assert run.reads == ("AGENTS.md",)
    assert (run.cost_usd, run.turns, run.input_tokens, run.output_tokens) == (0.12, 3, 100, 5)
    assert run.error is None


def test_parse_claude_stream_without_result_is_an_error() -> None:
    assert parse_claude_stream([]).error == "no result event"


def test_openai_chat_loop_runs_tool_calls_and_prices_tokens(tmp_path: Path) -> None:
    replies = iter(
        [
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {
                                        "name": "bash",
                                        "arguments": json.dumps({"command": "echo hi"}),
                                    },
                                },
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
            },
            {
                "choices": [{"message": {"role": "assistant", "content": "done"}}],
                "usage": {"prompt_tokens": 2000, "completion_tokens": 50},
            },
        ]
    )
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=next(replies))

    spec = ModelSpec(
        "m",
        "openai-chat",
        "x",
        base_url="http://local/v1",
        price_in_per_mtok=1.0,
        price_out_per_mtok=10.0,
    )
    client = httpx.Client(transport=httpx.MockTransport(handler))
    run = run_openai_chat(spec, tmp_path, "do it", client=client)
    assert run.commands == (Command("echo hi", 0, "hi\n"),)
    assert run.final_text == "done" and run.error is None and run.turns == 2
    assert run.cost_usd == pytest.approx((3000 * 1.0 + 150 * 10.0) / 1e6)
    assert seen[1]["messages"][-1]["content"].startswith("exit code 0")  # type: ignore[index]


def test_openai_chat_http_error_is_reported(tmp_path: Path) -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401, text="no")))
    run = run_openai_chat(ModelSpec("m", "openai-chat", "x"), tmp_path, "p", client=client)
    assert run.error is not None and run.error.startswith("http 401")


def test_models_file_loads_and_matrix_renders() -> None:
    names = [m.name for m in load_models(["sonnet", "haiku", "ollama"])]
    assert names == ["sonnet", "haiku", "ollama"]
    assert "| merge-dedupe | - |" in render_matrix([], ["sonnet"], ["merge-dedupe"])
