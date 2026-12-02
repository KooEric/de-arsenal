"""What can leave the project (design G5): sensitive columns, overrides, dispatches, injection.

Evidence names files, keys, columns and counts only; a sampled value never appears.

Scoring: the information items (sensitive columns, dispatch allowances, and "nothing
found" outcomes) are `na`, so they never move a grade. Weight is 1 on those only
because `CheckResult.weight` must be at least 1; `na` is not scored. Only the
warnings (weight 3) count, and only where the condition is present. A project with
`sensitivity.yaml` and no downgrade gets one `security.override` pass.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

import yaml
from pydantic import ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.security import (
    ColumnProfile,
    Overrides,
    Sensitivity,
    classify,
    find_injection,
    load_overrides,
)
from arsenal_core.security.overrides import FILENAME
from arsenal_core.security.sensitivity import is_sensitive_name
from censor.context import ProjectContext
from censor.model import CheckResult, Dimension, Status
from censor.reading import DataReading, Profile
from censor.result import make_result
from censor.target import AuditContext

if TYPE_CHECKING:
    from pilum.spec import DispatchSpec

_INFO_WEIGHT: Final = 1  # `na` is never scored; 1 is the lowest weight the schema allows
_WARN_WEIGHT: Final = 3
_DOWNGRADES: Final = frozenset({Sensitivity.PLAIN, Sensitivity.CATEGORICAL})
_OVERRIDE_FIX: Final = (
    "values of this column can reach an LLM prompt; label it sensitive or free_text, "
    "or remove the entry"
)
_INJECTION_FIX: Final = (
    "treat this column as untrusted input: keep it out of LLM prompts or label it "
    "sensitive in sensitivity.yaml"
)


def _result(
    check_id: str, weight: int, status: Status, subject: str, evidence: str, fix: str = ""
) -> CheckResult:
    return make_result(check_id, Dimension.SECURITY, weight, status, subject, evidence, fix)


# --- Quick: sensitivity.yaml ---------------------------------------------------------


def check_override_downgrades(ctx: ProjectContext) -> list[CheckResult]:
    """Warn for each sensitive-named column overridden to `plain` or `categorical`.

    A malformed file raises (with its name), which the runner reports as an error.
    """
    if not (ctx.root / FILENAME).is_file():
        return [_result("security.override", _INFO_WEIGHT, Status.NA, FILENAME, f"no {FILENAME}")]
    downgraded = [
        (key, label)
        for key, label in load_overrides(ctx.root).items()
        if label in _DOWNGRADES and is_sensitive_name(key.rpartition(".")[2])
    ]
    if not downgraded:
        evidence = "no sensitive-named column is overridden to plain or categorical"
        return [_result("security.override", _WARN_WEIGHT, Status.PASS, FILENAME, evidence)]
    return [
        _result(
            f"security.override:{key}",
            _WARN_WEIGHT,
            Status.WARN,
            FILENAME,
            f"{key}: a sensitive-named column is overridden to {label.value}",
            _OVERRIDE_FIX,
        )
        for key, label in downgraded
    ]


# --- Quick: Pilum dispatch specs -----------------------------------------------------


def _spec_failure(error: FatalError) -> str:
    """Why a spec did not load, without quoting any of its text."""
    cause = error.__cause__
    if isinstance(cause, ValidationError):
        locations = (".".join(str(p) for p in e["loc"]) or "(top level)" for e in cause.errors())
        fields = sorted(set(locations))
        return f"not a valid dispatch spec (check {', '.join(fields)})"
    if isinstance(cause, yaml.YAMLError):
        return "invalid YAML"
    if isinstance(cause, FileNotFoundError):
        return "file not found"
    if isinstance(cause, OSError):
        return "cannot read the file"
    return "could not load the dispatch spec"


def _pilum_loader() -> Callable[[Path], DispatchSpec] | None:
    """Pilum's own spec loader, or None: censor does not depend on pilum."""
    try:
        from pilum.loader import load_dispatch
    except ImportError:
        return None
    return load_dispatch


def _dispatch_result(load_dispatch: Callable[[Path], DispatchSpec], path: Path) -> CheckResult:
    try:
        spec = load_dispatch(path)
    except FatalError as error:
        return _result(
            f"security.dispatch:{path.name}",
            _INFO_WEIGHT,
            Status.NA,
            str(path),
            f"could not read: {_spec_failure(error)}",
        )
    allowed = spec.safety.allow_sensitive
    evidence = (
        f"allowed to send sensitive columns: {', '.join(allowed)}"
        if allowed
        else "allows no sensitive column"
    )
    return _result(f"security.dispatch:{spec.name}", _INFO_WEIGHT, Status.NA, str(path), evidence)


def check_dispatch(ctx: AuditContext) -> list[CheckResult]:
    """One information item per `--dispatch` spec: the columns it may send."""
    if not ctx.dispatch_specs:
        return []
    load_dispatch = _pilum_loader()
    if load_dispatch is None:
        evidence = "pilum is not installed, so the dispatch specs were not read"
        subject = ", ".join(str(p) for p in ctx.dispatch_specs)
        return [_result("security.dispatch", _INFO_WEIGHT, Status.NA, subject, evidence)]
    return [_dispatch_result(load_dispatch, path) for path in ctx.dispatch_specs]


# --- Standard: output data -----------------------------------------------------------


def _column(profile: Profile, name: str, dtype: str) -> ColumnProfile:
    return ColumnProfile(
        name=name,
        dtype=dtype,
        samples=tuple(profile.column_samples.get(name, ())),
        distinct_count=profile.distinct_counts.get(name),
        row_count=profile.non_null_counts.get(name, 0),
        min_value_count=profile.min_value_counts.get(name),
    )


def _classified(
    reading: DataReading, profile: Profile, overrides: Overrides
) -> dict[str, Sensitivity]:
    return {
        name: classify(
            _column(profile, name, dtype), override=overrides.lookup(reading.label, name)
        )
        for name, dtype in profile.column_types.items()
    }


def _injected(profile: Profile, columns: list[str]) -> dict[str, int]:
    counts = {
        c: sum(1 for v in profile.column_samples.get(c, ()) if find_injection(v)) for c in columns
    }
    return {c: n for c, n in counts.items() if n}


def _reading_results(
    reading: DataReading, profile: Profile, overrides: Overrides
) -> list[CheckResult]:
    labels = _classified(reading, profile, overrides)
    sensitive = sorted(c for c, s in labels.items() if s is Sensitivity.SENSITIVE)
    listed = (
        f"sensitive columns: {', '.join(sensitive)}" if sensitive else "no sensitive column found"
    )
    results = [
        _result(
            f"security.sensitive_columns:{reading.label}",
            _INFO_WEIGHT,
            Status.NA,
            reading.label,
            f"{listed} (classified from a sample)",
        )
    ]
    free_text = sorted(c for c, s in labels.items() if s is Sensitivity.FREE_TEXT)
    hits = _injected(profile, free_text)
    check_id = f"security.injection:{reading.label}"
    if hits:
        total = sum(hits.values())
        where = ", ".join(f"{c} {n}" for c, n in sorted(hits.items()))
        evidence = f"{total} sampled values look like prompt injection ({where})"
        results.append(
            _result(check_id, _WARN_WEIGHT, Status.WARN, reading.label, evidence, _INJECTION_FIX)
        )
    else:
        scanned = sum(len(profile.column_samples.get(c, ())) for c in free_text)
        evidence = f"no prompt injection in {scanned} sampled free-text values"
        results.append(_result(check_id, _INFO_WEIGHT, Status.NA, reading.label, evidence))
    return results


def check_egress(ctx: AuditContext) -> list[CheckResult]:
    """Per profiled reading: its sensitive columns, and injection phrases in free text."""
    profiled = [(r, r.profile) for r in ctx.readings if r.profile is not None]
    if not profiled:
        return []
    overrides = load_overrides(ctx.root)
    results: list[CheckResult] = []
    for reading, profile in profiled:
        results.extend(_reading_results(reading, profile, overrides))
    return results
