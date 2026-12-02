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
_VALIDATORS: Final = frozenset({"luhn", "rrn_date"})

Kind = Literal["secret", "pii"]
Validator = Literal["luhn", "rrn_date"]


@dataclass(frozen=True, slots=True)
class Pattern:
    """One named value pattern; ``validator`` post-checks each regex match."""

    id: str
    name: str
    kind: Kind
    regex: re.Pattern[str]
    validator: Validator | None = None

    def matches(self, text: str) -> Iterator[tuple[int, int]]:
        """``(start, end)`` spans of regex matches that pass the validator.

        A validator may accept a shorter prefix of the match (a card number followed
        by more digit groups), so the span can end before the regex match does.
        """
        for found in self.regex.finditer(text):
            end = _validated_end(self.validator, found.group())
            if end is not None:
                yield found.start(), found.start() + end


def _validated_end(validator: Validator | None, candidate: str) -> int | None:
    if validator is None:
        return len(candidate)
    if validator == "rrn_date":
        return len(candidate) if _plausible_yymmdd(candidate[:6]) else None
    return _luhn_end(candidate)


def _plausible_yymmdd(digits: str) -> bool:
    month, day = int(digits[2:4]), int(digits[4:6])
    return 1 <= month <= 12 and 1 <= day <= 31


def _luhn_end(candidate: str) -> int | None:
    """Longest 13-19 digit prefix ending at a group boundary that passes Luhn."""
    ends = [len(candidate)]
    count = 0
    for index, char in enumerate(candidate):
        if char.isdigit():
            count += 1
        elif 13 <= count <= 19:
            ends.append(index)
    for end in sorted(set(ends), reverse=True):
        if _luhn(candidate[:end]):
            return end
    return None


def _luhn(candidate: str) -> bool:
    digits = [int(ch) for ch in candidate if ch.isdigit()]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return 13 <= len(digits) <= 19 and total % 10 == 0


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


def _mask_kind(text: str, kind: Kind, mask: str) -> str:
    for pattern in _of_kind(kind):
        pieces: list[str] = []
        cursor = 0
        for start, end in pattern.matches(text):
            pieces += [text[cursor:start], mask]
            cursor = end
        if pieces:
            text = "".join(pieces) + text[cursor:]
    return text


def mask_pii(text: str, *, mask: str = MASK) -> str:
    """Replace every validated PII match in ``text`` with ``mask``."""
    return _mask_kind(text, "pii", mask)


def mask_secrets(text: str, *, mask: str = MASK) -> str:
    """Replace every secret-pattern match (API keys, tokens, private key headers) with ``mask``."""
    return _mask_kind(text, "secret", mask)
