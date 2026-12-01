"""What the agent did, read deterministically from its shell commands.

- invocation errors: a DE Arsenal CLI called with a wrong subcommand, flag or argument
  (click exits 2 and prints "No such command/option" and the like). Each is mapped to
  the guide that teaches that CLI, via guides.toml. These are the "misread instructions"
  in the report, and the count decides whether an MCP server is worth building.
- guides read: which guide files the agent opened, by shell or by a read tool.
"""

from __future__ import annotations

import re
import shlex
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from evals.agent_skills.drivers import AgentRun
from evals.agent_skills.scenario import REPO

GUIDES_TOML = REPO / "plugins/de-arsenal/guides.toml"
_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")
_USAGE_ERROR = re.compile(
    r"No such (command|option)|Got unexpected extra argument|Missing (argument|option)"
    r"|Invalid value for|unrecognized arguments|invalid choice"
)
_GUIDE_PATH = re.compile(r"(?:references|skills)/([a-z]+)(?:\.md|/SKILL\.md)")
USAGE_EXIT_CODE = 2


@dataclass(frozen=True)
class InvocationError:
    tool: str
    guide: str  # guide that teaches the tool; "" if none
    command: str
    message: str


@dataclass(frozen=True)
class Analysis:
    tool_calls: int
    invocation_errors: tuple[InvocationError, ...]
    guides_read: tuple[str, ...]
    missed_guides: tuple[str, ...]  # expected by the scenario but never opened


@cache
def tool_guides() -> dict[str, str]:
    """CLI name -> guide that teaches it. A package's CLI shares the package's name."""
    data = tomllib.loads(GUIDES_TOML.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for guide in data.get("guide", []):
        for package in guide.get("packages", []):
            mapping.setdefault(str(package).removeprefix("de-"), str(guide["name"]))
    return mapping


def tools_in(command: str) -> list[str]:
    known = tool_guides()
    found: list[str] = []
    for segment in _SEGMENT_SPLIT.split(command):
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        tokens = [tok for tok in tokens if "=" not in tok.split("/")[0]]  # FOO=bar prefixes
        while tokens and tokens[0] in {"uv", "run", "uvx", "time", "env", "sudo"}:
            tokens = tokens[1:]
        if tokens and Path(tokens[0]).name in known:
            found.append(Path(tokens[0]).name)
    return found


def _error_tool(tools: list[str], output: str) -> str:
    usage = re.search(r"Usage: (\S+)", output)
    if usage and Path(usage.group(1)).name in tools:
        return Path(usage.group(1)).name
    return tools[-1]


def analyze(run: AgentRun, expected_guides: tuple[str, ...]) -> Analysis:
    guides = tool_guides()
    calls = 0
    errors: list[InvocationError] = []
    for cmd in run.commands:
        tools = tools_in(cmd.command)
        calls += len(tools)
        if not tools:
            continue
        if cmd.exit_code == USAGE_EXIT_CODE or _USAGE_ERROR.search(cmd.output):
            tool = _error_tool(tools, cmd.output)
            message = next(
                (ln.strip() for ln in cmd.output.splitlines() if _USAGE_ERROR.search(ln)),
                cmd.output.strip().splitlines()[-1] if cmd.output.strip() else "",
            )
            errors.append(InvocationError(tool, guides.get(tool, ""), cmd.command[:200], message))
    texts = [c.command for c in run.commands] + list(run.reads)
    read = sorted({m for text in texts for m in _GUIDE_PATH.findall(text)})
    missed = tuple(g for g in expected_guides if g not in read)
    return Analysis(calls, tuple(errors), tuple(read), missed)
