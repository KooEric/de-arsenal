"""YAML → 검증된 TransformSpec (M3 Task 3.5). arsenal-core 로더 패턴 재사용.

- ${VAR} 환경변수 치환 (비밀은 YAML에 두지 않는다)
- 검증 실패 시 필드 경로가 담긴 FatalError
"""

from pathlib import Path

import yaml
from pydantic import ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.yaml_io import substitute_env, yaml_error_summary
from gladius.spec import TransformSpec


def load_transform(path: Path) -> TransformSpec:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        raise FatalError(f"spec file not found: {path}") from e
    except UnicodeDecodeError as e:
        raise FatalError(f"spec file {path} is not valid UTF-8: {e}") from e
    except OSError as e:
        raise FatalError(f"cannot read spec file {path}: {e}") from e

    try:
        raw = substitute_env(yaml.safe_load(text))
    except yaml.YAMLError as e:
        raise FatalError(f"invalid YAML in {path}: {yaml_error_summary(e)}") from e
    try:
        return TransformSpec.model_validate(raw)
    except ValidationError as e:
        lines = [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()]
        raise FatalError(f"invalid transform spec {path}:\n  " + "\n  ".join(lines)) from e
