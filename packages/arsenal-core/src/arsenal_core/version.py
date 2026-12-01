"""`--version` support shared by every DE Arsenal CLI.

Kept free of Typer so arsenal-core stays a plain library: each CLI declares the
option itself and passes ``version_callback(...)`` as its eager callback.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from importlib.metadata import PackageNotFoundError, version


def version_line(distribution: str, fallback: str) -> str:
    """Return ``"<distribution> <version>"``, preferring installed metadata over ``fallback``."""
    try:
        resolved = version(distribution)
    except PackageNotFoundError:
        resolved = fallback
    return f"{distribution} {resolved}"


def installed_versions(distributions: Iterable[str]) -> list[str]:
    """Return ``version_line`` for each distribution that is installed, skipping the rest."""
    lines: list[str] = []
    for distribution in distributions:
        try:
            lines.append(f"{distribution} {version(distribution)}")
        except PackageNotFoundError:
            continue
    return lines


def version_callback(
    distribution: str,
    fallback: str,
    extra: Callable[[], Iterable[str]] | None = None,
) -> Callable[[bool], None]:
    """Build an eager option callback that prints the version line and exits 0.

    ``extra`` may return further lines (e.g. sibling tool versions) printed after
    the first line, which always stays ``"<distribution> <version>"``.
    """

    def _callback(value: bool) -> None:
        if not value:
            return
        print(version_line(distribution, fallback))
        if extra is not None:
            for line in extra():
                print(line)
        sys.exit(0)

    return _callback
