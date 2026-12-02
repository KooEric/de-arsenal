"""arsenal_core.security — shared secret/PII patterns and redaction."""

from __future__ import annotations

import time

import pytest

from arsenal_core.security import (
    load_patterns,
    mask_pii,
    mask_secrets,
    match_pii,
    match_secret,
    redact,
    redact_url,
)
from arsenal_core.security.patterns import parse_patterns


def test_redact_masks_longest_secret_first() -> None:
    assert redact("tok=abcd1234 abcd", ["abcd", "abcd1234"]) == "tok=*** ***"


def test_redact_ignores_short_secrets() -> None:
    assert redact("id=abc", ["abc"]) == "id=abc"


def test_redact_masks_url_password() -> None:
    assert redact("connect pw9999 failed", ["postgres://u:pw9999@h/db"]) == "connect *** failed"


def test_redact_custom_mask() -> None:
    assert redact("x secret1 y", ["secret1"], mask="<redacted-dsn>") == "x <redacted-dsn> y"


def test_redact_url_masks_password_and_query() -> None:
    assert redact_url("https://u:pw@h/p?token=x&a=1") == "https://u:***@h/p?token=***&a=***"


def test_match_secret_known_kinds() -> None:
    assert match_secret("AKIAABCDEFGHIJKLMNOP") == "AWS access key"
    assert match_secret("-----BEGIN OPENSSH PRIVATE KEY-----") is not None
    assert match_secret("sk-ant-" + "a" * 30) is not None
    assert match_secret("hello world") is None


@pytest.mark.parametrize(
    "value", ["kim@example.com", "010-1234-5678", "900101-1234567", "4111 1111 1111 1111"]
)
def test_match_pii_detects(value: str) -> None:
    assert match_pii(value) is not None


def test_card_requires_luhn() -> None:
    assert match_pii("4111 1111 1111 1112") is None


def test_mask_pii_inside_sentence() -> None:
    assert (
        mask_pii("Could not convert string 'kim@example.com' to INT")
        == "Could not convert string '***' to INT"
    )


def test_patterns_yaml_ships_in_package() -> None:
    assert {p.kind for p in load_patterns()} == {"secret", "pii"}


def test_redact_url_unparsable_returns_mask() -> None:
    assert redact_url("http://[::1", mask="<x>") == "<x>"


def test_redact_tolerates_unparsable_url_secret() -> None:
    assert redact("a http://[bad b", ["http://[bad"]) == "a *** b"


def test_mask_pii_keeps_non_luhn_digits() -> None:
    text = "order 4111 1111 1111 1112 card 4111-1111-1111-1111"
    assert mask_pii(text) == "order 4111 1111 1111 1112 card ***"


def test_match_secret_reports_censor_names() -> None:
    assert match_secret("token: ghp_" + "a" * 36) == "GitHub token"
    assert match_secret("sk-" + "a" * 24) == "API secret key"


_ENTRY = "patterns:\n  - {id: x, name: x, kind: pii, regex: a"


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("[]", "top-level 'patterns' list"),
        ("patterns:\n  - nope", "expected a mapping"),
        ("patterns:\n  - {id: x, name: x, kind: pii}", "regex"),
        ("patterns:\n  - {id: x, name: x, kind: other, regex: a}", "unknown kind"),
        (_ENTRY + ", validator: crc}", "unknown validator"),
    ],
)
def test_malformed_patterns_raise(document: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_patterns(document)


@pytest.mark.parametrize(
    "text",
    [
        "QUJD" * 50_000,
        "1-" * 100_000,
        "1 " * 100_000,
        "a@" * 100_000,
        "a." * 100_000 + "@",
        "x@" + "a." * 100_000,
        "-----BEGIN " + "A " * 100_000,
        "1" * 200_000,
    ],
    ids=[
        "letters",
        "digit-dash",
        "digit-space",
        "at-runs",
        "dotted-local",
        "dotted-domain",
        "key-header",
        "digits",
    ],
)
def test_adversarial_input_is_fast(text: str) -> None:
    started = time.perf_counter()
    match_pii(text)
    mask_pii(text)
    match_secret(text)
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("value", ["1764633600000", "order 1234561234567"])
def test_rrn_requires_plausible_birth_date(value: str) -> None:
    assert match_pii(value) is None


def test_rrn_with_valid_date_matches() -> None:
    assert match_pii("900101-1234567") == "resident registration number"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("4111 1111 1111 1111 12", "*** 12"),
        ("card 4111 1111 1111 1111 03 26", "card *** 03 26"),
        ("x-4111111111111111", "x-***"),
    ],
)
def test_card_found_in_longer_digit_runs(text: str, masked: str) -> None:
    assert match_pii(text) == "card number"
    assert mask_pii(text) == masked


def test_card_not_matched_after_digit_dash() -> None:
    assert match_pii("7-4111111111111111") is None


def test_redact_overlapping_secrets() -> None:
    assert redact("abcdefghi", ["abcdef", "defghi"]) == "***"


def test_redact_masks_percent_decoded_url_password() -> None:
    assert redact("auth p@ss!word failed", ["postgres://u:p%40ss%21word@h/db"]) == "auth *** failed"


def test_mask_secrets_masks_every_secret_span() -> None:
    token = "ghp_" + "A" * 36
    key = "sk-ant-api03-" + "b" * 30
    text = f"Could not convert string '{key}' to INT32; also {token}"
    assert mask_secrets(text) == "Could not convert string '***' to INT32; also ***"
    assert mask_secrets(text, mask="#") == "Could not convert string '#' to INT32; also #"
    assert mask_secrets("kim@example.com hello") == "kim@example.com hello"
