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
from dataclasses import dataclass, field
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
    "treat this column as untrusted input: label it sensitive in sensitivity.yaml to keep "
    "it out of LLM prompts and previews, and remove or quarantine the flagged rows; the "
    "warning stays while the text is in the data"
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
        for key, label in load_overrides(ctx.root).original_items()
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
    except (FatalError, UnicodeDecodeError) as error:
        reason = _spec_failure(error) if isinstance(error, FatalError) else "the file is not UTF-8"
        return _result(
            f"security.dispatch:{path.name}",
            _INFO_WEIGHT,
            Status.NA,
            str(path),
            f"could not read: {reason}",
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
    results: list[CheckResult] = []
    seen: dict[str, int] = {}
    for path in ctx.dispatch_specs:
        result = _dispatch_result(load_dispatch, path)
        seen[result.id] = seen.get(result.id, 0) + 1
        if seen[result.id] > 1:  # two specs with one name: keep ids unique
            result = result.model_copy(update={"id": f"{result.id}#{seen[result.id]}"})
        results.append(result)
    return results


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


def _values(count: int) -> str:
    return f"{count} sampled value" + ("" if count == 1 else "s")


@dataclass
class _Scan:
    """Injection tally for one column name, over every reading that has it as a text column."""

    hits: int = 0
    scanned: int = 0
    readings: list[str] = field(default_factory=list[str])


def _sensitive_columns(
    reading: DataReading, profile: Profile, labels: dict[str, Sensitivity]
) -> CheckResult:
    if profile.egress_error is not None:
        listed = f"not classified ({profile.egress_error})"
    else:
        sensitive = sorted(c for c, s in labels.items() if s is Sensitivity.SENSITIVE)
        found = ", ".join(sensitive) if sensitive else "none found"
        listed = f"sensitive columns: {found} (classified from a sample)"
    return _result(
        f"security.sensitive_columns:{reading.label}",
        _INFO_WEIGHT,
        Status.NA,
        reading.label,
        listed,
    )


def _tally(scans: dict[str, _Scan], label: str, profile: Profile, columns: list[str]) -> None:
    for c in columns:
        values = profile.column_samples.get(c, ())
        scan = scans.setdefault(c, _Scan())
        scan.hits += sum(1 for v in values if find_injection(v))
        scan.scanned += len(values)
        scan.readings.append(label)


def _injection_results(scans: dict[str, _Scan], *, project: bool) -> list[CheckResult]:
    """One item per column with hits: WARN for a project, NA for a bare data target.

    A bare target has no security checks of its own, so a false positive there must not
    create a security score that was not there before.
    """
    flagged = {c: s for c, s in scans.items() if s.hits}
    if not flagged:
        scanned = sum(s.scanned for s in scans.values())
        evidence = f"0 of {_values(scanned)} in text columns look like prompt injection"
        subject = ", ".join(sorted({r for s in scans.values() for r in s.readings})) or "-"
        return [_result("security.injection", _INFO_WEIGHT, Status.NA, subject, evidence)]
    status, weight = (Status.WARN, _WARN_WEIGHT) if project else (Status.NA, _INFO_WEIGHT)
    return [
        _result(
            f"security.injection:{column}",
            weight,
            status,
            ", ".join(scan.readings),
            f"{scan.hits} of {_values(scan.scanned)} in {column} look like prompt injection",
            _INJECTION_FIX,
        )
        for column, scan in sorted(flagged.items())
    ]


def check_egress(ctx: AuditContext) -> list[CheckResult]:
    """Sensitive columns per profiled reading; injection phrases per text column."""
    profiled = [(r, r.profile) for r in ctx.readings if r.profile is not None]
    if not profiled:
        return []
    overrides = load_overrides(ctx.root)
    results: list[CheckResult] = []
    scans: dict[str, _Scan] = {}
    for reading, profile in profiled:
        labels = _classified(reading, profile, overrides)
        results.append(_sensitive_columns(reading, profile, labels))
        if profile.egress_error is None:
            # Every text column, whatever its label: a column labelled sensitive (by a
            # PII value or sensitivity.yaml) is kept out of prompts and previews, but its
            # values still reach `arsenal query` results and allow_sensitive dispatches.
            _tally(scans, reading.label, profile, sorted(profile.column_samples))
    if any(p.egress_error is None for _, p in profiled):
        results += _injection_results(scans, project=ctx.project is not None)
    return results
