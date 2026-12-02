"""Every tool that masks credentials does it through ``arsenal_core.security``."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

CALLERS = [
    "packages/hasta/src/hasta/redact.py",
    "packages/pilum/src/pilum/destination.py",
    "packages/pugio/src/pugio/sinks/redshift.py",
    "packages/censor/src/censor/postgres.py",
    "packages/censor/src/censor/checks/security.py",
]


@pytest.mark.parametrize("path", CALLERS)
def test_caller_uses_core_security(path: str) -> None:
    assert "arsenal_core.security" in (REPO_ROOT / path).read_text(encoding="utf-8")
