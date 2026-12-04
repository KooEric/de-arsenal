"""YAML loader for the dedicated Hasta stream specification."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from arsenal_core.errors import FatalError
from arsenal_core.yaml_io import substitute_env, yaml_error_summary
from hasta.spec import StreamSpec


def load_stream(path: Path) -> StreamSpec:
    try:
        raw = substitute_env(yaml.safe_load(path.read_text(encoding="utf-8")))
    except FileNotFoundError as error:
        raise FatalError(f"stream spec file not found: {path}") from error
    except UnicodeDecodeError as error:
        raise FatalError(f"stream spec {path} is not valid UTF-8: {error}") from error
    except OSError as error:
        raise FatalError(f"cannot read stream spec {path}: {error}") from error
    except yaml.YAMLError as error:
        raise FatalError(f"invalid YAML in {path}: {yaml_error_summary(error)}") from error
    try:
        return StreamSpec.model_validate(raw)
    except ValidationError as error:
        lines = [
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        ]
        raise FatalError(f"invalid stream spec {path}:\n  " + "\n  ".join(lines)) from error
