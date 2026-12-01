"""Run scenarios x models x runs and write a pass/fail matrix with cost, latency and misreads.

    uv run python -m evals.agent_skills.run --models sonnet,haiku --scenarios merge-dedupe
    uv run python -m evals.agent_skills.run --models ollama --runs 3

Output, under evals/agent_skills/results/<run-id>/ (git-ignored):
  results.jsonl  one row per (scenario, model, run): grade, cost, latency, analysis
  traces.jsonl   every shell command each agent ran, with exit code and output head
  matrix.md      the scenario x model table and the misread-instruction summary
  work/          the agents' workspaces, kept for inspection
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import typing as t
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import yaml

from evals.agent_skills.analysis import Analysis, analyze
from evals.agent_skills.drivers import AgentRun, ModelSpec, run_agent
from evals.agent_skills.grade import Grade, grade
from evals.agent_skills.scenario import HERE, REPO, Scenario, load_scenarios, prepare_workspace

MODELS_FILE = HERE / "models.yaml"
RESULTS_DIR = HERE / "results"


@dataclass(frozen=True)
class Outcome:
    scenario: str
    model: str
    run: int
    grade: Grade
    agent: AgentRun
    analysis: Analysis


def load_models(names: list[str]) -> list[ModelSpec]:
    data = t.cast(dict[str, t.Any], yaml.safe_load(MODELS_FILE.read_text(encoding="utf-8")))
    known = t.cast(dict[str, dict[str, t.Any]], data["models"])
    unknown = [n for n in names if n not in known]
    if unknown:
        raise SystemExit(f"unknown model(s): {', '.join(unknown)}; have {', '.join(known)}")
    return [ModelSpec(name=n, **known[n]) for n in names]


def build_bundle(out: Path) -> Path:
    """The same portable bundle users copy into a project: AGENTS.md + .agents/skills."""
    dist = out / "dist"
    subprocess.run(
        [sys.executable, str(REPO / "scripts/build_skill.py"), "--dist", str(dist)],
        check=True,
        capture_output=True,
    )
    return dist / "agents"


def run_one(scenario: Scenario, spec: ModelSpec, run: int, bundle: Path, out: Path) -> Outcome:
    label = f"{scenario.id}/{spec.name}-{run}"
    workspace = prepare_workspace(scenario, bundle, out / "work" / label)
    agent = run_agent(spec, workspace, scenario.prompt)
    result = grade(scenario, workspace, out / "grade" / label)
    analysis = analyze(agent, scenario.guides)
    print(f"{label}: {result.failure_mode} {agent.latency_s:.0f}s", file=sys.stderr)
    return Outcome(scenario.id, spec.name, run, result, agent, analysis)


def write_results(outcomes: list[Outcome], out: Path) -> None:
    with (out / "results.jsonl").open("w", encoding="utf-8") as rf:
        for o in outcomes:
            agent = {k: v for k, v in asdict(o.agent).items() if k not in ("commands", "reads")}
            row = {
                "scenario": o.scenario,
                "model": o.model,
                "run": o.run,
                **asdict(o.grade),
                "agent": agent,
                "analysis": asdict(o.analysis),
            }
            rf.write(json.dumps(row, ensure_ascii=False) + "\n")
    with (out / "traces.jsonl").open("w", encoding="utf-8") as tf:
        for o in outcomes:
            for c in o.agent.commands:
                row = {"scenario": o.scenario, "model": o.model, "run": o.run, **asdict(c)}
                tf.write(json.dumps(row, ensure_ascii=False) + "\n")


def _cell(group: list[Outcome]) -> str:
    if not group:
        return "-"
    passed = sum(o.grade.passed for o in group)
    costs = [o.agent.cost_usd for o in group if o.agent.cost_usd is not None]
    cost = f"${sum(costs) / len(costs):.3f}" if costs else "-"
    latency = sum(o.agent.latency_s for o in group) / len(group)
    fails = Counter(o.grade.failure_mode for o in group if not o.grade.passed)
    mark = "PASS" if passed == len(group) else "FAIL"
    head = f"{mark} {passed}/{len(group)}"
    why = f" {fails.most_common(1)[0][0]}" if fails else ""
    return f"{head}{why} · {cost} · {latency:.0f}s"


def render_matrix(outcomes: list[Outcome], models: list[str], scenarios: list[str]) -> str:
    lines = [
        "| scenario | " + " | ".join(models) + " |",
        "|---|" + "---|" * len(models),
    ]
    for s in scenarios:
        cells = [_cell([o for o in outcomes if o.scenario == s and o.model == m]) for m in models]
        lines.append(f"| {s} | " + " | ".join(cells) + " |")
    lines += ["", "Cell: pass count · mean cost per run · mean agent latency.", ""]
    lines += ["## Failures", ""]
    for o in outcomes:
        if not o.grade.passed:
            detail = o.grade.detail.replace("\n", " ")[:300]
            lines.append(f"- {o.scenario} / {o.model}-{o.run}: **{o.grade.failure_mode}** {detail}")
    lines += ["", "## Misread instructions (CLI invocation errors)", ""]
    for m in models:
        errs = [e for o in outcomes if o.model == m for e in o.analysis.invocation_errors]
        calls = sum(o.analysis.tool_calls for o in outcomes if o.model == m)
        lines.append(f"- **{m}**: {len(errs)} of {calls} DE Arsenal CLI calls were usage errors")
        for e in errs[:10]:
            lines.append(f"  - [{e.guide or '?'}] `{e.command[:120]}` → {e.message[:160]}")
    lines += ["", "## Guides opened", ""]
    for o in outcomes:
        read = ", ".join(o.analysis.guides_read) or "none"
        missed = ", ".join(o.analysis.missed_guides) or "-"
        lines.append(f"- {o.scenario} / {o.model}-{o.run}: read {read}; never opened {missed}")
    if any(o.agent.error for o in outcomes):
        lines += ["", "## Agent errors", ""]
        for o in outcomes:
            if o.agent.error:
                lines.append(f"- {o.scenario} / {o.model}-{o.run}: {o.agent.error}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--models", required=True, help="comma-separated names from models.yaml")
    p.add_argument("--scenarios", default="", help="comma-separated ids (default: all)")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--jobs", type=int, default=2, help="agent runs at once")
    p.add_argument("--run-id", default=datetime.now().strftime("%Y%m%d-%H%M%S"))
    args = p.parse_args(argv)

    models = load_models([m for m in args.models.split(",") if m])
    scenarios = load_scenarios([s for s in args.scenarios.split(",") if s] or None)
    out = RESULTS_DIR / args.run_id
    out.mkdir(parents=True, exist_ok=True)
    bundle = build_bundle(out)
    jobs = [(s, m, r) for s in scenarios for m in models for r in range(1, args.runs + 1)]

    def job(item: tuple[Scenario, ModelSpec, int]) -> Outcome:
        scenario, spec, run = item
        return run_one(scenario, spec, run, bundle, out)

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        outcomes = list(pool.map(job, jobs))
    write_results(outcomes, out)
    matrix = render_matrix(outcomes, [m.name for m in models], [s.id for s in scenarios])
    (out / "matrix.md").write_text(f"# Agent skill eval {args.run_id}\n\n{matrix}", "utf-8")
    print(matrix)
    print(f"results: {out}", file=sys.stderr)
    return 0 if all(o.grade.passed for o in outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
