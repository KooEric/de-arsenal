"""PL-ADR-6: refuse to send sensitive columns the spec does not allow.

Which columns leave is read from the destination templates; each one is classified
with ``arsenal_core.security.classify`` over the first ``SENSITIVE_SAMPLE_ROWS``
source rows and ``sensitivity.yaml`` (dataset name = the dispatch name). A
``sensitive`` column must be listed in ``safety.allow_sensitive``; there is no
run-time flag that skips this, so every allowance is in the reviewed spec file.
Messages carry column names only, never values.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Final

from arsenal_core.errors import FatalError
from arsenal_core.execution.canonical import canonical_json
from arsenal_core.security import ColumnProfile, Overrides, Sensitivity, classify
from pilum.spec import DestinationSpec, DispatchSpec, body_fields, record_fields

SENSITIVE_SAMPLE_ROWS: Final = 1000


def sent_columns(destination: DestinationSpec, columns: Sequence[str]) -> tuple[str, ...]:
    """The columns whose values leave, in ``columns`` order.

    No ``body`` and no ``text`` sends the whole record. Otherwise it is every
    ``{column}`` in ``url``, ``text``, ``delete.url`` and anywhere in a nested
    ``body``. ``${NAME}`` is an environment variable (and stays literal in a body),
    and header values are never filled from the record, so neither counts.
    """

    if destination.body is None and destination.text is None:
        return tuple(dict.fromkeys(columns))
    used = record_fields(destination.url) | body_fields(destination.body)
    if destination.text is not None:
        used |= record_fields(destination.text)
    if destination.delete is not None:
        used |= record_fields(destination.delete.url)
    return tuple(column for column in dict.fromkeys(columns) if column in used)


def _value_dtype(value: object) -> str:
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, int):
        return "BIGINT"
    if isinstance(value, float):
        return "DOUBLE"
    if isinstance(value, datetime):
        return "TIMESTAMP"
    if isinstance(value, date):
        return "DATE"
    return "VARCHAR"


def _value_key(value: object) -> str:
    """A hashable stand-in for a value; nested dicts and lists included."""
    try:
        return canonical_json(value)
    except (TypeError, ValueError):  # NaN, or a type JSON cannot hold
        return f"{type(value).__name__}:{value!r}"


def _profile(name: str, values: list[object]) -> ColumnProfile:
    present = [value for value in values if value is not None]
    dtypes = {_value_dtype(value) for value in present}
    counts = Counter(_value_key(value) for value in present)
    return ColumnProfile(
        name=name,
        dtype=dtypes.pop() if len(dtypes) == 1 else "VARCHAR",
        samples=tuple(present),
        distinct_count=len(counts),
        row_count=len(present),
        min_value_count=min(counts.values()) if counts else None,
    )


def column_profiles(
    rows: Sequence[Mapping[str, Any]], columns: Sequence[str]
) -> tuple[ColumnProfile, ...]:
    """One profile per column, all counted over the same first-N-rows sample.

    Rows are the JSON-safe records Pilum sends, so the dtype is inferred from the
    Python values (dates arrive as ISO strings and take the string path; only
    the boolean/plain distinction matters once name and value rules have run).
    """

    sample = rows[:SENSITIVE_SAMPLE_ROWS]
    return tuple(_profile(name, [row.get(name) for row in sample]) for name in columns)


def blocked_columns(
    spec: DispatchSpec, rows: Sequence[Mapping[str, Any]], overrides: Overrides
) -> tuple[str, ...]:
    """Sent columns that classify ``sensitive`` and are not in ``safety.allow_sensitive``.

    ``allow_sensitive`` matches column names case-insensitively, like
    ``sensitivity.yaml`` keys and DuckDB identifiers.
    """

    first: Mapping[str, Any] = rows[0] if rows else {}
    columns = [*first, *(key for key in spec.key if key not in first)]
    allowed = {name.casefold() for name in spec.safety.allow_sensitive}
    blocked: list[str] = []
    for profile in column_profiles(rows, sent_columns(spec.destination, columns)):
        if profile.name.casefold() in allowed:
            continue
        label = classify(profile, override=overrides.lookup(spec.name, profile.name))
        if label == Sensitivity.SENSITIVE:
            blocked.append(profile.name)
    return tuple(blocked)


def sensitive_message(spec: DispatchSpec, blocked: Sequence[str]) -> str:
    names = ", ".join(blocked)
    return (
        f"dispatch '{spec.name}' would send sensitive column(s): {names}. Either pick only "
        "the columns the destination needs with `destination.body` (or `text`), or list "
        "them under `safety.allow_sensitive` in the spec (PL-ADR-6)"
    )


def check_sensitive(
    spec: DispatchSpec, rows: Sequence[Mapping[str, Any]], overrides: Overrides
) -> None:
    """Raise before anything is sent when a sent column is sensitive and not allowed."""

    blocked = blocked_columns(spec, rows, overrides)
    if blocked:
        raise FatalError(sensitive_message(spec, blocked))
