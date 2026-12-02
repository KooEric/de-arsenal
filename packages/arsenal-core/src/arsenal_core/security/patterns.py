"""Secret and PII value patterns, loaded once from the packaged ``patterns.yaml``."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Final, Literal, cast

import yaml

MASK: Final = "***"
_RESOURCE: Final = "patterns.yaml"
_KINDS: Final = frozenset({"secret", "pii"})
_VALIDATORS: Final = frozenset({"luhn"})

Kind = Literal["secret", "pii"]
Validator = Literal["luhn"]


@dataclass(frozen=True, slots=True)
class Pattern:
    """One named value pattern; ``validator`` post-checks each regex match."""

    id: str
    name: str
    kind: Kind
    regex: re.Pattern[str]
    validator: Validator | None = None

    def matches(self, text: str) -> Iterator[re.Match[str]]:
        """Regex matches that also pass the validator."""
        for found in self.regex.finditer(text):
            if self.validator is None or _luhn(found.group()):
                yield found


def _luhn(candidate: str) -> bool:
    digits = [int(ch) for ch in candidate if ch.isdigit()]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return bool(digits) and total % 10 == 0


def _parse_entry(entry: object, position: int) -> Pattern:
    where = f"{_RESOURCE} entry {position}"
    if not isinstance(entry, Mapping):
        raise ValueError(f"{where}: expected a mapping")
    raw = cast(Mapping[str, object], entry)
    fields = {key: raw.get(key) for key in ("id", "name", "kind", "regex")}
    missing = [key for key, value in fields.items() if not isinstance(value, str) or not value]
    if missing:
        raise ValueError(f"{where}: missing or non-string field(s) {', '.join(missing)}")
    kind, validator = fields["kind"], raw.get("validator")
    if kind not in _KINDS:
        raise ValueError(f"{where}: unknown kind {kind!r}")
    if validator is not None and validator not in _VALIDATORS:
        raise ValueError(f"{where}: unknown validator {validator!r}")
    return Pattern(
        id=cast(str, fields["id"]),
        name=cast(str, fields["name"]),
        kind=cast(Kind, kind),
        regex=re.compile(cast(str, fields["regex"])),
        validator=cast("Validator | None", validator),
    )


def parse_patterns(text: str) -> tuple[Pattern, ...]:
    """Parse a ``patterns.yaml`` document; malformed entries raise ``ValueError``."""
    document: object = yaml.safe_load(text)
    entries: object = None
    if isinstance(document, Mapping):
        entries = cast(Mapping[str, object], document).get("patterns")
    if not isinstance(entries, list):
        raise ValueError(f"{_RESOURCE}: expected a top-level 'patterns' list")
    items = cast(list[object], entries)
    return tuple(_parse_entry(entry, index) for index, entry in enumerate(items, start=1))


@cache
def load_patterns() -> tuple[Pattern, ...]:
    """All packaged patterns, in file order."""
    package = __package__ or "arsenal_core.security"
    return parse_patterns(files(package).joinpath(_RESOURCE).read_text("utf-8"))


def _of_kind(kind: Kind) -> tuple[Pattern, ...]:
    return tuple(pattern for pattern in load_patterns() if pattern.kind == kind)


def _first_match(text: str, kind: Kind) -> str | None:
    for pattern in _of_kind(kind):
        if next(pattern.matches(text), None) is not None:
            return pattern.name
    return None


def match_secret(text: str) -> str | None:
    """Name of the first secret pattern found anywhere in ``text``."""
    return _first_match(text, "secret")


def match_pii(value: str) -> str | None:
    """Name of the first PII pattern found anywhere in ``value``."""
    return _first_match(value, "pii")


def mask_pii(text: str, *, mask: str = MASK) -> str:
    """Replace every validated PII match in ``text`` with ``mask``."""
    for pattern in _of_kind("pii"):
        spans = [found.span() for found in pattern.matches(text)]
        for start, end in reversed(spans):
            text = text[:start] + mask + text[end:]
    return text
