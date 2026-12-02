"""Load -> check -> score. The one entry point the CLI calls."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from arsenal_core.errors import FatalError
from censor import __version__
from censor.checks import QUICK_CHECKS, STANDARD_CHECKS
from censor.context import load_context
from censor.model import AuditReport
from censor.readings import read_targets
from censor.runner import run_checks
from censor.scoring import score_checks
from censor.target import AuditContext, DataTarget, ScanOptions, Tier, kind_of

_MEMORY_LIMIT: Final = re.compile(r"\d+(\.\d+)?\s*[KMGT]i?B", re.IGNORECASE)


def new_run_id(tier: str, now: datetime | None = None) -> str:
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{moment:%Y%m%d-%H%M%S}-{tier}"


@dataclass(frozen=True)
class AuditRequest:
    root: Path  # project directory, or where a data target's history goes
    tier: Tier = "quick"
    now: datetime | None = None
    data: DataTarget | None = None
    key: tuple[str, ...] = ()
    time_column: str | None = None
    max_age_hours: float | None = None
    scan: ScanOptions = field(default_factory=ScanOptions)
    dispatch_specs: tuple[Path, ...] = ()  # Pilum specs whose allowances are reported


@dataclass(frozen=True)
class AuditOutcome:
    report: AuditReport
    tool_errors: tuple[str, ...] = ()  # the target could not be read: exit code 2


def _validate(request: AuditRequest) -> None:
    scan = request.scan
    if request.data is not None and request.tier == "quick":
        raise FatalError(
            "a data target needs --tier standard: the quick tier reads project files only"
        )
    if scan.sample_percent is not None and not 0 < scan.sample_percent <= 100:
        raise FatalError("--sample must be above 0 and at most 100 (percent)")
    if scan.since is not None and request.time_column is None:
        raise FatalError("--since needs --time-column")
    if not _MEMORY_LIMIT.fullmatch(scan.memory_limit.strip()):
        raise FatalError(f"invalid --memory-limit {scan.memory_limit!r}: use a size such as 4GB")
    if scan.timeout_seconds <= 0:
        raise FatalError("--timeout must be above 0 seconds")
    if request.max_age_hours is not None and request.max_age_hours < 0:
        raise FatalError("--max-age-hours must not be negative")
    for spec in request.dispatch_specs:
        if not spec.is_file():
            raise FatalError(f"--dispatch {spec}: no such file")


def _context(request: AuditRequest, now: datetime) -> AuditContext:
    root = request.root.absolute()
    if request.data is None:
        return AuditContext(
            kind="project",
            root=root,
            now=now,
            project=load_context(root),
            max_age_hours=request.max_age_hours,
            dispatch_specs=request.dispatch_specs,
        )
    return AuditContext(
        kind=kind_of(request.data),
        root=root,
        now=now,
        data=request.data,
        key=request.key,
        time_column=request.time_column,
        max_age_hours=request.max_age_hours,
        scan=request.scan,
        dispatch_specs=request.dispatch_specs,
    )


def run_audit(request: AuditRequest) -> AuditOutcome:
    now = (request.now or datetime.now(UTC)).astimezone(UTC)
    _validate(request)
    ctx = _context(request, now)
    groups = QUICK_CHECKS
    if request.tier == "standard":
        ctx = replace(ctx, readings=read_targets(ctx))
        groups = STANDARD_CHECKS
    checks = run_checks(ctx, groups)
    scored = score_checks(checks)
    report = AuditReport(
        run_id=new_run_id(request.tier, now),
        tier=request.tier,
        target=str(ctx.root) if ctx.data is None else ctx.data.label,
        target_kind=ctx.kind,
        censor_version=__version__,
        score=scored.score,
        grade=scored.grade,
        capped_by_blocker=scored.capped_by_blocker,
        dimensions=scored.dimensions,
        checks=checks,
        sample=next((r.sample for r in ctx.readings if r.sample), None),
        since=request.scan.since.isoformat() if request.scan.since else None,
        notices=[r.notice for r in ctx.readings if r.notice],
    )
    return AuditOutcome(report, tuple(r.tool_error for r in ctx.readings if r.tool_error))


def audit_project(root: Path, *, now: datetime | None = None) -> AuditReport:
    """Quick audit of a project (reads files only)."""
    return run_audit(AuditRequest(root=root, tier="quick", now=now)).report
