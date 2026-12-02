"""README Security model section and the 0.9 upgrade note name the egress boundary's pieces."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("readme", ["README.md", "README.ko.md"])
def test_security_model_section(readme: str) -> None:
    text = (REPO_ROOT / readme).read_text(encoding="utf-8")
    assert "Security model" in text
    for needle in ["sensitivity.yaml", "arsenal peek", "allow_sensitive", "censor"]:
        assert needle in text


def test_upgrade_note_mentions_pilum_block() -> None:
    assert "allow_sensitive" in (REPO_ROOT / "docs/upgrade-0.9.md").read_text(encoding="utf-8")
