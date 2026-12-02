"""Deterministic column sensitivity classification (design G2).

Rules, first match wins: override → sensitive column name → PII value in a sample →
categorical → free_text → plain. ``dataset_pii=True`` turns a ``free_text`` result into
``sensitive``; an explicit override is never promoted.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final, cast

from pydantic import BaseModel, ConfigDict

from arsenal_core.security.patterns import match_pii

CATEGORICAL_MAX_DISTINCT: Final = 50
CATEGORICAL_MAX_RATIO: Final = 0.2

_STRING_DTYPES: Final = ("VARCHAR", "TEXT", "STRING", "CHAR")

# A column name is sensitive when one of its tokens is one of these.
_SENSITIVE_TOKENS: Final = frozenset(
    {
        "email",
        "phone",
        "cellphone",
        "mobile",
        "tel",
        "ssn",
        "rrn",
        "jumin",
        "card",
        "account",
        "iban",
        "passport",
        "password",
        "passwd",
        "pwd",
        "token",
        "secret",
        "credential",
        "credentials",
        "address",
        "birth",
        "birthday",
        "birthdate",
        "dob",
        # person names written as one lowercase word
        "username",
        "fullname",
        "firstname",
        "lastname",
        "givenname",
        "familyname",
        "surname",
        "nickname",
        "realname",
    }
)
# ``name`` alone is too broad (table_name, file_name, product_name); it only counts
# right after one of these person-ish tokens (user_name, customerName, full-name).
_PERSON_PREFIXES: Final = frozenset(
    {
        "user",
        "full",
        "first",
        "last",
        "middle",
        "given",
        "family",
        "maiden",
        "legal",
        "real",
        "nick",
        "display",
        "person",
        "customer",
        "client",
        "member",
        "contact",
        "holder",
        "owner",
        "recipient",
        "sender",
        "receiver",
        "buyer",
        "seller",
        "patient",
        "employee",
        "guardian",
    }
)
# A trailing qualifier describes the field rather than holding it: card_type,
# account_status, token_count. PII values in such a column are still caught by samples.
_QUALIFIERS: Final = frozenset(
    {
        "type",
        "kind",
        "brand",
        "category",
        "status",
        "count",
        "cnt",
        "tier",
        "level",
        "issuer",
        "network",
        "flag",
        "len",
        "length",
    }
)
# Korean names are usually written without separators, so these match as substrings.
_KOREAN_TERMS: Final = (
    "이메일",
    "전화",
    "휴대폰",
    "연락처",
    "주민",
    "카드번호",
    "계좌",
    "비밀번호",
    "주소",
    "생년월일",
    "이름",
    "성명",
)

_CAMEL_LOWER_UPPER: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CAMEL_ACRONYM: Final = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_LETTER_DIGIT: Final = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_SEPARATORS: Final = re.compile(r"[\W_]+")


class Sensitivity(StrEnum):
    SENSITIVE = "sensitive"
    CATEGORICAL = "categorical"
    FREE_TEXT = "free_text"
    PLAIN = "plain"


class ColumnProfile(BaseModel):
    """What ``classify`` needs to know about one column; ``samples`` may hold any type."""

    model_config = ConfigDict(frozen=True)

    name: str
    dtype: str
    samples: tuple[object, ...] = ()
    distinct_count: int | None = None
    row_count: int = 0


def name_tokens(name: str) -> tuple[str, ...]:
    """``customerPhone_no2`` → ``("customer", "phone", "no", "2")``."""
    spaced = _CAMEL_LOWER_UPPER.sub(" ", name)
    spaced = _CAMEL_ACRONYM.sub(" ", spaced)
    spaced = _LETTER_DIGIT.sub(" ", spaced)
    return tuple(token.lower() for token in _SEPARATORS.split(spaced) if token)


def is_sensitive_name(name: str) -> bool:
    """True when the column name says it holds personal or secret data."""
    tokens = name_tokens(name)
    if not tokens or tokens[-1] in _QUALIFIERS:
        return False
    if any(term in name for term in _KOREAN_TERMS):
        return True
    for index, token in enumerate(tokens):
        if token in _SENSITIVE_TOKENS:
            return True
        if token == "name" and index > 0 and tokens[index - 1] in _PERSON_PREFIXES:
            return True
    return False


def is_string_dtype(dtype: str) -> bool:
    upper = dtype.upper()
    return any(marker in upper for marker in _STRING_DTYPES)


def _as_text(value: object) -> str | None:
    """A sample as text for PII matching; ``None`` when it has no usable text form."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, bytes | bytearray):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, memoryview):
        return cast("memoryview[int]", value).tobytes().decode("utf-8", errors="replace")
    try:
        return str(value)
    except Exception:  # a sample's __str__ must never break classification
        return None


def has_pii_sample(samples: tuple[object, ...]) -> bool:
    for sample in samples:
        text = _as_text(sample)
        if text and match_pii(text) is not None:
            return True
    return False


def _is_categorical(column: ColumnProfile) -> bool:
    distinct, rows = column.distinct_count, column.row_count
    if distinct is None or rows <= 0:
        return False
    return distinct <= CATEGORICAL_MAX_DISTINCT and distinct / rows <= CATEGORICAL_MAX_RATIO


def classify(
    column: ColumnProfile,
    *,
    override: Sensitivity | None = None,
    dataset_pii: bool = False,
) -> Sensitivity:
    """Sensitivity of one column under the design's rule order."""
    if override is not None:
        return override
    if is_sensitive_name(column.name) or has_pii_sample(column.samples):
        return Sensitivity.SENSITIVE
    if not is_string_dtype(column.dtype):
        return Sensitivity.PLAIN
    if _is_categorical(column):
        return Sensitivity.CATEGORICAL
    return Sensitivity.SENSITIVE if dataset_pii else Sensitivity.FREE_TEXT
