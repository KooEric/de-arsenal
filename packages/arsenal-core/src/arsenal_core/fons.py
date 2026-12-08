"""Read the data sources registered with fons (https://github.com/KooEric/fons).

fons keeps named sources in ``sources.yaml`` (format: fons ``docs/sources-yaml.md``):
a global file and a project file ``.fons/sources.yaml`` whose names win. A source
added once with ``fons add shop postgres://...`` can then be named in de-arsenal
specs and options instead of repeating its connection string.

The file holds locations, never secrets: ``${VAR}`` is read from the environment when
a source is used (:meth:`FonsSource.dsn`), not when the file is loaded, so loading
sources for validation needs no credentials.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote, urlsplit

import yaml

from arsenal_core.errors import FatalError, MissingEnvError
from arsenal_core.yaml_io import yaml_error_summary

VERSION = 1
KINDS = ("files", "postgres", "mysql", "sqlite", "duckdb")
DATABASE_KINDS = ("postgres", "mysql", "sqlite", "duckdb")

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class FonsSource:
    name: str
    kind: str
    url: str
    path: Path  # the sources.yaml it came from

    def dsn(self) -> str:
        """The connection string with ``${VAR}`` filled in, in the form each driver reads.

        postgres: the URL as is (libpq and DuckDB both read it). mysql: the key=value
        form of the DuckDB mysql extension. sqlite and duckdb: the file path.
        """
        url = _expand(self.url)
        if self.kind == "mysql":
            return _mysql_dsn(url)
        if self.kind == "sqlite":
            return url.removeprefix("sqlite:")
        return url


def global_path() -> Path:
    """``$FONS_HOME/sources.yaml``, else ``$XDG_CONFIG_HOME/fons``, else ``~/.config/fons``."""
    if home := os.environ.get("FONS_HOME"):
        return Path(home) / "sources.yaml"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "fons" / "sources.yaml"


def project_path(cwd: Path | None = None) -> Path:
    return (cwd or Path.cwd()) / ".fons" / "sources.yaml"


def load_sources(cwd: Path | None = None) -> dict[str, FonsSource]:
    """All sources by name; a project source replaces a global one of the same name."""
    sources: dict[str, FonsSource] = {}
    for path in (global_path(), project_path(cwd)):
        sources.update(_read(path))
    return sources


def get_source(name: str, *, kinds: tuple[str, ...] = KINDS, cwd: Path | None = None) -> FonsSource:
    """One source by name, refused unless its kind is one of ``kinds``."""
    sources = load_sources(cwd)
    source = sources.get(name)
    if source is None:
        known = ", ".join(sorted(sources)) or "none registered"
        raise FatalError(
            f"no fons source named {name!r} (known: {known}). "
            f"Add it with: fons add {name} <location>"
        )
    if source.kind not in kinds:
        raise FatalError(
            f"fons source {name!r} is {source.kind}; this needs one of: {', '.join(kinds)}"
        )
    return source


def _read(path: Path) -> dict[str, FonsSource]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise FatalError(f"{path}: {yaml_error_summary(e)}") from e
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise FatalError(f"{path}: expected a mapping with version and sources")
    doc = cast(dict[str, Any], data)
    if doc.get("version") != VERSION:
        raise FatalError(
            f"{path}: sources.yaml version {doc.get('version')!r} is not supported "
            f"(this de-arsenal reads version {VERSION}); update de-arsenal or fons"
        )
    raw: object = doc.get("sources") or {}
    if not isinstance(raw, dict):
        raise FatalError(f"{path}: sources must be a mapping of name to source")
    out: dict[str, FonsSource] = {}
    for name, entry in cast(dict[Any, Any], raw).items():
        if not isinstance(name, str) or not _NAME.match(name):
            raise FatalError(f"{path}: source name {name!r} must match {_NAME.pattern}")
        if not isinstance(entry, dict):
            raise FatalError(f"{path}: source {name!r} must have kind and url")
        fields = cast(dict[str, Any], entry)
        kind, url = fields.get("kind"), fields.get("url")
        if kind not in KINDS:
            raise FatalError(f"{path}: source {name!r} has unknown kind {kind!r}")
        if not isinstance(url, str) or not url:
            raise FatalError(f"{path}: source {name!r} needs a url")
        out[name] = FonsSource(name=name, kind=kind, url=url, path=path)
    return out


def _expand(value: str) -> str:
    def repl(match: re.Match[str]) -> str:
        resolved = os.environ.get(match.group(1))
        if resolved is None:
            raise MissingEnvError(match.group(1))
        return resolved

    return _ENV.sub(repl, value)


def _mysql_dsn(url: str) -> str:
    parts = urlsplit(url)
    fields = {
        "host": parts.hostname,
        "port": str(parts.port) if parts.port else None,
        "user": unquote(parts.username) if parts.username else None,
        "passwd": unquote(parts.password) if parts.password else None,
        "database": parts.path.lstrip("/") or None,
    }
    return " ".join(f"{k}={v}" for k, v in fields.items() if v)
