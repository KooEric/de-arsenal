"""``${VAR}`` values are substituted after YAML parsing, so they are always literal."""

from pathlib import Path

import pytest
import yaml

from arsenal_core.errors import MissingEnvError
from arsenal_core.spec.loader import load_pipeline
from arsenal_core.yaml_io import substitute_env

SPEC = """
name: demo
# an example in a comment must not need ${NOT_SET_ANYWHERE}
source:
  type: rest
  url: https://api.example.com/items
  headers:
    Authorization: Bearer ${API_TOKEN}
  pagination:
    mode: page
    param: page
    size_param: per_page
    size: 50
sink:
  type: parquet
  path: ./data/demo
"""


@pytest.mark.parametrize(
    "secret",
    ["abc #def", "a: b", "*star", "{braces}", "123456", "true", 'it\'s "quoted"', "line1\nline2"],
)
def test_secret_with_yaml_syntax_stays_literal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, secret: str
) -> None:
    monkeypatch.setenv("API_TOKEN", secret)
    path = tmp_path / "spec.yaml"
    path.write_text(SPEC, encoding="utf-8")
    spec = load_pipeline(path)
    assert spec.source.type == "rest"
    assert spec.source.headers["Authorization"] == f"Bearer {secret}"


def test_substitution_walks_lists_and_leaves_keys_and_non_strings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VALUE", "v")
    document = yaml.safe_load("a: ['${VALUE}', 3, true]\n'${VALUE}': x\n")
    assert substitute_env(document) == {"a": ["v", 3, True], "${VALUE}": "x"}


def test_unset_variable_in_a_value_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    with pytest.raises(MissingEnvError, match="NOT_SET_ANYWHERE"):
        substitute_env({"token": "${NOT_SET_ANYWHERE}"})
