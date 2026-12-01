"""Drivers: run one model as an agent in a workspace and return what it did.

- claude-cli   `claude -p` headless, with the user's own Claude Code credential. Claude
               keeps its native scaffold (Bash, Read, Write, Edit tools); user plugins,
               hooks, MCP servers and skills are kept out so only the bundle in the
               workspace guides it.
- openai-chat  a minimal agent loop over any OpenAI Chat Completions endpoint with one
               `bash` tool: OpenAI, OpenRouter, Ollama, mlx_lm.server, rapid-mlx. This is
               the scaffold a Codex-like or local-LLM agent has.

Both return the shell commands the agent ran, with exit codes, so the report can show
which CLI invocations a model got wrong.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import typing as t
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx

SYSTEM_PROMPT = (
    "You are a data engineering agent working in the current directory, which is the "
    "person's project. Read AGENTS.md first, then the DE Arsenal guides it points to under "
    ".agents/skills/de-arsenal/. The DE Arsenal CLIs (arsenal, gladius, pugio and the rest) "
    "are installed on PATH. Work without asking questions: make reasonable choices, run the "
    "commands yourself, and end with a short report of what you did."
)
COMMAND_TIMEOUT_SECONDS = 180
OUTPUT_CHARS = 8000
CLAUDE_TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep")
_EXIT_CODE = re.compile(r"^Exit code (\d+)", re.MULTILINE)


@dataclass(frozen=True)
class Command:
    command: str
    exit_code: int | None  # None when the driver cannot tell
    output: str  # head of stdout+stderr


@dataclass(frozen=True)
class AgentRun:
    commands: tuple[Command, ...] = ()
    reads: tuple[str, ...] = ()  # files opened with a read tool (shell `cat` is in commands)
    cost_usd: float | None = None
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    turns: int = 0
    error: str | None = None  # the agent did not finish normally (timeout, API error, max turns)
    final_text: str = ""


@dataclass(frozen=True)
class ModelSpec:
    name: str
    driver: str  # claude-cli | openai-chat
    model: str
    base_url: str | None = None
    base_url_env: str | None = None
    api_key_env: str | None = None
    price_in_per_mtok: float | None = None
    price_out_per_mtok: float | None = None
    max_turns: int = 40
    timeout_s: int = 900
    extra: dict[str, t.Any] = field(default_factory=dict[str, t.Any])


def _agent_env() -> dict[str, str]:
    """The agent's shell never sees API keys."""
    return {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}


# --- claude-cli -----------------------------------------------------------------------------


def parse_claude_stream(lines: t.Iterable[str]) -> AgentRun:
    """Turn `claude -p --output-format stream-json` events into an AgentRun."""
    pending: dict[str, str] = {}  # tool_use id -> bash command
    commands: list[Command] = []
    reads: list[str] = []
    result: dict[str, t.Any] = {}
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        event = t.cast(dict[str, t.Any], json.loads(line))
        kind = event.get("type")
        if kind == "result":
            result = event
            continue
        message = t.cast(dict[str, t.Any], event.get("message") or {})
        raw_content: t.Any = message.get("content")
        if not isinstance(raw_content, list):
            continue
        for block in t.cast(list[dict[str, t.Any]], raw_content):
            if kind == "assistant" and block.get("type") == "tool_use":
                inp = t.cast(dict[str, t.Any], block.get("input") or {})
                if block.get("name") == "Bash":
                    pending[str(block.get("id"))] = str(inp.get("command", ""))
                elif block.get("name") == "Read":
                    reads.append(str(inp.get("file_path", "")))
            elif kind == "user" and block.get("type") == "tool_result":
                cmd = pending.pop(str(block.get("tool_use_id")), None)
                if cmd is None:
                    continue
                text = _tool_result_text(block.get("content"))
                code = _EXIT_CODE.search(text)
                exit_code = int(code.group(1)) if code else (1 if block.get("is_error") else 0)
                commands.append(Command(cmd, exit_code, text[:OUTPUT_CHARS]))
    usage = t.cast(dict[str, t.Any], result.get("usage") or {})
    in_tokens = sum(
        int(usage.get(k, 0) or 0)
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    error = None
    if not result:
        error = "no result event"
    elif result.get("is_error") or result.get("subtype") != "success":
        error = f"{result.get('subtype')}: {str(result.get('result', ''))[:200]}"
    return AgentRun(
        commands=tuple(commands),
        reads=tuple(reads),
        cost_usd=float(result["total_cost_usd"]) if "total_cost_usd" in result else None,
        input_tokens=in_tokens,
        output_tokens=int(usage.get("output_tokens", 0) or 0),
        turns=int(result.get("num_turns", 0) or 0),
        error=error,
        final_text=str(result.get("result", "")),
    )


def _tool_result_text(content: t.Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = t.cast(list[t.Any], content)
        return "".join(
            str(t.cast(dict[str, t.Any], p).get("text", "")) for p in parts if isinstance(p, dict)
        )
    return ""


def run_claude_cli(spec: ModelSpec, workspace: Path, prompt: str) -> AgentRun:
    cmd = [
        "claude",
        "-p",
        prompt,
        "--model",
        spec.model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--setting-sources",
        "project",  # no user plugins, hooks or memory
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--append-system-prompt",
        SYSTEM_PROMPT,
        "--max-turns",
        str(spec.max_turns),
        "--allowedTools",
        *CLAUDE_TOOLS,
    ]
    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd, cwd=workspace, capture_output=True, text=True, timeout=spec.timeout_s
        )
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        run = parse_claude_stream(out.splitlines())
        return replace(run, latency_s=time.monotonic() - start, error=f"timeout {spec.timeout_s}s")
    run = parse_claude_stream(proc.stdout.splitlines())
    if proc.returncode != 0 and run.error is None:
        run = replace(run, error=f"claude exited {proc.returncode}: {proc.stderr[-200:]}")
    return replace(run, latency_s=time.monotonic() - start)


# --- openai-chat ----------------------------------------------------------------------------

BASH_TOOL = {
    "type": "function",
    "function": {
        "name": "bash",
        "description": "Run a shell command in the project directory and return its output.",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string", "description": "the command to run"}},
            "required": ["command"],
        },
    },
}


def run_shell(command: str, workspace: Path) -> Command:
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=workspace,
            env=_agent_env(),
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return Command(command, 124, f"timed out after {COMMAND_TIMEOUT_SECONDS}s")
    return Command(command, proc.returncode, (proc.stdout + proc.stderr)[:OUTPUT_CHARS])


def _base_url(spec: ModelSpec) -> str:
    env_url = os.environ.get(spec.base_url_env) if spec.base_url_env else None
    return (env_url or spec.base_url or "https://api.openai.com/v1").rstrip("/")


def run_openai_chat(
    spec: ModelSpec,
    workspace: Path,
    prompt: str,
    *,
    client: httpx.Client | None = None,
) -> AgentRun:
    key = os.environ.get(spec.api_key_env, "") if spec.api_key_env else ""
    headers = {"content-type": "application/json"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    http = client or httpx.Client(timeout=spec.timeout_s)
    messages: list[dict[str, t.Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    commands: list[Command] = []
    in_tok = out_tok = 0
    start = time.monotonic()
    error: str | None = f"max turns {spec.max_turns}"
    final_text = ""
    turns = 0
    for turns in range(1, spec.max_turns + 1):  # noqa: B007 - turns is reported
        if time.monotonic() - start > spec.timeout_s:
            error = f"timeout {spec.timeout_s}s"
            break
        body = {"model": spec.model, "messages": messages, "tools": [BASH_TOOL], **spec.extra}
        try:
            resp = http.post(f"{_base_url(spec)}/chat/completions", headers=headers, json=body)
        except httpx.HTTPError as e:
            error = f"transport: {e}"
            break
        if resp.status_code != 200:
            error = f"http {resp.status_code}: {resp.text[:200]}"
            break
        data = t.cast(dict[str, t.Any], resp.json())
        usage = t.cast(dict[str, t.Any], data.get("usage") or {})
        in_tok += int(usage.get("prompt_tokens", 0) or 0)
        out_tok += int(usage.get("completion_tokens", 0) or 0)
        message = t.cast(dict[str, t.Any], data["choices"][0]["message"])
        calls = t.cast(list[dict[str, t.Any]], message.get("tool_calls") or [])
        messages.append({k: v for k, v in message.items() if v is not None})
        if not calls:
            final_text = str(message.get("content") or "")
            error = None
            break
        for call in calls:
            command = _command_from_call(call)
            result = run_shell(command, workspace) if command else Command("", 2, "bad arguments")
            commands.append(result)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": f"exit code {result.exit_code}\n{result.output}",
                }
            )
    return AgentRun(
        commands=tuple(commands),
        cost_usd=_price(spec, in_tok, out_tok),
        latency_s=time.monotonic() - start,
        input_tokens=in_tok,
        output_tokens=out_tok,
        turns=turns,
        error=error,
        final_text=final_text,
    )


def _command_from_call(call: dict[str, t.Any]) -> str:
    raw = t.cast(dict[str, t.Any], call.get("function") or {}).get("arguments") or "{}"
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return ""
    return str(t.cast(dict[str, t.Any], args).get("command", "")) if isinstance(args, dict) else ""


def _price(spec: ModelSpec, in_tok: int, out_tok: int) -> float | None:
    if spec.price_in_per_mtok is None or spec.price_out_per_mtok is None:
        return None
    return (in_tok * spec.price_in_per_mtok + out_tok * spec.price_out_per_mtok) / 1_000_000


def run_agent(spec: ModelSpec, workspace: Path, prompt: str) -> AgentRun:
    if spec.driver == "claude-cli":
        return run_claude_cli(spec, workspace, prompt)
    if spec.driver == "openai-chat":
        return run_openai_chat(spec, workspace, prompt)
    raise ValueError(f"{spec.name}: unknown driver {spec.driver!r}")
