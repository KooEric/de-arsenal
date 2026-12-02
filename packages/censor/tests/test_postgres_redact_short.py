"""A DSN password shorter than the core's minimum is still masked by Censor."""

from __future__ import annotations

import pytest

from arsenal_core.security import MIN_SECRET_LEN
from censor.postgres import redact
from censor.target import PostgresTarget

TARGET = PostgresTarget("public.orders", "CENSOR_SHORT_PW_DSN")


def test_two_char_url_password_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CENSOR_SHORT_PW_DSN", "postgres://u:ab@h/d")
    assert redact("password rejected: ab", TARGET) == "password rejected: <redacted-dsn>"


def test_password_one_below_core_minimum_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    password = "x" * (MIN_SECRET_LEN - 1)
    monkeypatch.setenv("CENSOR_SHORT_PW_DSN", f"postgres://u:{password}@h/d")
    text = redact(f"auth failed for {password}", TARGET)
    assert password not in text
    assert text == "auth failed for <redacted-dsn>"


def test_keyword_dsn_short_password_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CENSOR_SHORT_PW_DSN", "host=h password=ab dbname=d")
    assert redact("bad ab", TARGET) == "bad <redacted-dsn>"
