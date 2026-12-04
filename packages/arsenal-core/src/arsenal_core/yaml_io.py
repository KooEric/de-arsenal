"""YAML 에러 → 사람이 읽는 한 줄 요약. 로더 3종(pugio/gladius/arsenal) 공용.

pyyaml의 str(YAMLError)는 캐럿이 그려진 여러 줄 덤프라 CLI 에러로는 시끄럽다 —
문제 설명과 위치만 남겨 FatalError 한 줄에 담는다. "선언이 인터페이스"인 제품에서
로더 에러 메시지 품질은 곧 UX다 (docs/06-conventions.md).
"""

import os
import re
from typing import Any

import yaml

from arsenal_core.errors import MissingEnvError

_ENV_PATTERN = re.compile(r"\$\{(\w+)\}")


def yaml_error_summary(e: yaml.YAMLError) -> str:
    """문제 설명 + (line, column) 한 줄. 위치 정보가 없으면 str(e) 그대로."""
    if isinstance(e, yaml.MarkedYAMLError) and e.problem is not None:
        mark = e.problem_mark
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        context = f"{e.context}: " if e.context else ""
        return f"{context}{e.problem}{where}"
    return str(e)


def substitute_env(value: Any) -> Any:
    """Replace ``${VAR}`` in every string value of a parsed YAML document.

    Substitution happens after parsing, so a value is always taken literally: a secret
    holding ``#``, ``:`` or quotes cannot be cut short or change the document's structure,
    and ``${VAR}`` inside a YAML comment is never read. Mapping keys are left as written.
    """
    if isinstance(value, str):
        return _ENV_PATTERN.sub(_env_value, value)
    if isinstance(value, dict):
        return {key: substitute_env(item) for key, item in value.items()}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list):
        return [substitute_env(item) for item in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def _env_value(match: re.Match[str]) -> str:
    resolved = os.environ.get(match.group(1))
    if resolved is None:
        raise MissingEnvError(match.group(1))
    return resolved
