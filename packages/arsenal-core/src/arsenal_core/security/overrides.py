"""Project overrides for column sensitivity, read from ``sensitivity.yaml``.

Format::

    columns:
      "*.memo": sensitive        # any dataset
      "orders_*.note": plain     # fnmatch pattern on the dataset name
      orders.email: categorical  # exact dataset

Keys are ``<dataset>.<column>``, split at the last dot, matched case-insensitively.
The most specific key wins: an exact dataset beats a pattern, a pattern beats ``*``,
a longer pattern beats a shorter one, and a remaining tie goes to the stricter label.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Final, cast

import yaml

from arsenal_core.errors import FatalError
from arsenal_core.security.sensitivity import Sensitivity
from arsenal_core.yaml_io import yaml_error_summary

FILENAME: Final = "sensitivity.yaml"
_TOP_LEVEL_KEYS: Final = frozenset({"columns"})
_GLOB_CHARS: Final = frozenset("*?[")
_LABELS: Final = ", ".join(label.value for label in Sensitivity)
# Higher leaks less; breaks ties between equally specific keys.
_STRICTNESS: Final = {
    Sensitivity.PLAIN: 0,
    Sensitivity.CATEGORICAL: 1,
    Sensitivity.FREE_TEXT: 2,
    Sensitivity.SENSITIVE: 3,
}


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects a mapping key written twice instead of keeping the last."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, Any]:
        seen: set[str | int | float | bool] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            key: object = self.construct_object(key_node, deep=deep)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if not isinstance(key, str | int | float | bool):
                continue  # unhashable keys are reported by SafeLoader itself
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


@dataclass(frozen=True, slots=True)
class _Entry:
    key: str
    dataset: str
    column: str
    label: Sensitivity
    original: str  # the key as written in the file, for messages (``orders.cardNo``)

    def specificity(self) -> tuple[int, int, int]:
        if self.dataset == "*":
            tier = 0
        elif _GLOB_CHARS.isdisjoint(self.dataset):
            tier = 2
        else:
            tier = 1
        return tier, len(self.dataset), _STRICTNESS[self.label]


@dataclass(frozen=True, slots=True)
class Overrides:
    """Parsed ``sensitivity.yaml``; entries are kept sorted by normalized key."""

    _entries: tuple[_Entry, ...] = ()

    @classmethod
    def empty(cls) -> Overrides:
        return cls()

    def lookup(self, dataset: str, column: str) -> Sensitivity | None:
        dataset, column = dataset.casefold(), column.casefold()
        hits = [
            entry
            for entry in self._entries
            if entry.column == column and fnmatchcase(dataset, entry.dataset)
        ]
        return max(hits, key=_Entry.specificity).label if hits else None

    def items(self) -> tuple[tuple[str, Sensitivity], ...]:
        return tuple((entry.key, entry.label) for entry in self._entries)

    def original_items(self) -> tuple[tuple[str, Sensitivity], ...]:
        """Like ``items`` but with each key as written, so ``cardNo`` keeps its camel case.

        Use it where the column name is inspected again (``is_sensitive_name``)."""
        return tuple((entry.original, entry.label) for entry in self._entries)

    def digest(self) -> str:
        """sha256 hex of the normalized mapping; ``""`` when there are no entries."""
        if not self._entries:
            return ""
        payload = json.dumps([[key, label.value] for key, label in self.items()])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_overrides(root: Path) -> Overrides:
    """Read ``root / "sensitivity.yaml"``; a missing file means no overrides."""
    path = root / FILENAME
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Overrides.empty()
    except (OSError, UnicodeDecodeError) as exc:
        raise FatalError(f"{path}: cannot read file ({type(exc).__name__})") from None
    try:
        document: object = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise FatalError(f"{path}: invalid YAML: {yaml_error_summary(exc)}") from None
    return Overrides(_parse_columns(path, _columns_of(path, document)))


def _columns_of(path: Path, document: object) -> Mapping[object, object]:
    if document is None:
        return {}
    if not isinstance(document, Mapping):
        raise FatalError(f"{path}: top level must be a mapping with a 'columns' key")
    top = cast(Mapping[object, object], document)
    unknown = sorted(str(key) for key in top if key not in _TOP_LEVEL_KEYS)
    if unknown:
        raise FatalError(f"{path}: unknown top-level key(s) {', '.join(unknown)}; expected columns")
    columns = top.get("columns")
    if columns is None:
        return {}
    if not isinstance(columns, Mapping):
        raise FatalError(f"{path}: 'columns' must be a mapping of '<dataset>.<column>' to a label")
    return cast(Mapping[object, object], columns)


def _parse_columns(path: Path, columns: Mapping[object, object]) -> tuple[_Entry, ...]:
    entries: dict[str, _Entry] = {}
    for raw_key, raw_label in columns.items():
        entry = _parse_entry(path, raw_key, raw_label)
        previous = entries.get(entry.key)
        if previous is not None and previous.label is not entry.label:
            raise FatalError(
                f"{path}: conflicting entries for key {entry.key!r} (keys are case-insensitive)"
            )
        entries[entry.key] = entry
    return tuple(entries[key] for key in sorted(entries))


def _parse_entry(path: Path, raw_key: object, raw_label: object) -> _Entry:
    if not isinstance(raw_key, str):
        raise FatalError(f"{path}: 'columns' keys must be strings of the form '<dataset>.<column>'")
    dataset, dot, column = raw_key.rpartition(".")
    if not dot or not dataset or not column:
        raise FatalError(
            f"{path}: key {raw_key!r} must be '<dataset>.<column>'"
            " (use '*.<column>' for any dataset)"
        )
    if not _GLOB_CHARS.isdisjoint(column):
        raise FatalError(
            f"{path}: key {raw_key!r} has a pattern in the column part;"
            " only the dataset part may use '*', '?' or '['"
        )
    try:
        label = Sensitivity(raw_label) if isinstance(raw_label, str) else None
    except ValueError:
        label = None
    if label is None:
        # The bad value itself is not echoed: it may be data pasted in by mistake.
        raise FatalError(f"{path}: key {raw_key!r} has an unknown label; expected one of {_LABELS}")
    key = raw_key.casefold()
    dataset, _, column = key.rpartition(".")
    return _Entry(key=key, dataset=dataset, column=column, label=label, original=raw_key)
