"""Deterministic column sensitivity classification (design G2).

Rules, first match wins: override → sensitive column name → PII or secret value in a sample →
plain dtype → categorical → (``dataset_pii``: sensitive) → label of a small lookup table
(categorical) → free_text. ``dataset_pii=True`` turns a ``free_text`` result into
``sensitive``; an explicit override is never promoted.

Only allow-listed numeric, date/time, boolean, UUID and interval dtypes are ``plain``;
every other dtype (strings, ENUM, JSON, BLOB, nested, unknown) takes the string path.
A boolean column is never sensitive by name alone, since its values cannot carry PII.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final, cast

from pydantic import BaseModel, ConfigDict, Field

from arsenal_core.security.patterns import match_pii, match_secret

CATEGORICAL_MAX_DISTINCT: Final = 50
CATEGORICAL_MAX_RATIO: Final = 0.2
# A small table can still be categorical when every value repeats at least this often.
CATEGORICAL_MIN_VALUE_COUNT: Final = 2
# A label column of a small lookup table (7 products, 12 regions) is categorical even though
# every value is unique: the whole table has at most LABEL_MAX_ROWS rows, the column name
# ends in a label word, and every value is a short label, not a sentence.
LABEL_MAX_ROWS: Final = 50
LABEL_MAX_CHARS: Final = 40
LABEL_MAX_WORDS: Final = 4
_LABEL_TOKENS: Final = frozenset(
    {"name", "nm", "title", "label", "category", "type", "kind", "brand", "model", "tag"}
)

# A column name is sensitive when one of its tokens (or the token minus a plural
# ``s``/``es``) is one of these.
_SENSITIVE_TOKENS: Final = frozenset(
    [
        "email",
        "mail",
        "phone",
        "cellphone",
        "mobile",
        "tel",
        "hp",
        "ssn",
        "rrn",
        "jumin",
        "resident",
        "card",
        "cvv",
        "account",
        "acct",
        "iban",
        "passport",
        "password",
        "passwd",
        "pwd",
        "pw",
        "token",
        "secret",
        "apikey",
        "credential",
        "address",
        "addr",
        "birth",
        "birthday",
        "birthdate",
        "dob",
        "username",
        "fullname",
        "firstname",
        "lastname",
        "givenname",
        "familyname",
        "surname",
        "nickname",
        "realname",
    ]
)
# Long, unambiguous stems that also count inside a concatenated token (useremail).
_SENSITIVE_STEMS: Final = [
    "email",
    "phone",
    "passw",
    "jumin",
    "address",
    "birth",
    "passport",
    "credential",
    "firstname",
    "lastname",
    "username",
    "fullname",
    "customername",
    "membername",
    "cardnumber",
    "creditcard",
    "apikey",
]
# Token pairs that are sensitive together but not apart: api_key, cc_num, social_security.
_SENSITIVE_PAIRS: Final = {
    "key": frozenset({"api", "access", "secret", "private"}),
    "num": frozenset({"cc"}),
    "number": frozenset({"cc"}),
    "no": frozenset({"cc"}),
    "security": frozenset({"social"}),
}
# ``name``/``nm`` count after a person-ish token (user_name, customerNm), or when the
# whole column is ``name`` plus optional locale suffixes (name, name_kr, nameEn).
_NAME_TOKENS: Final = frozenset({"name", "nm"})
_PERSON_PREFIXES: Final = frozenset(
    [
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
        "cust",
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
    ]
)
_LOCALE_SUFFIXES: Final = frozenset(
    ["kr", "ko", "kor", "en", "eng", "ja", "jp", "jpn", "zh", "cn", "chn", "local"]
)
# A trailing qualifier describes the field rather than holding it: card_type,
# account_status, token_count. PII values in such a column are still caught by samples.
_QUALIFIERS: Final = frozenset(
    [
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
    ]
)
# Korean names are usually written without separators, so these match as substrings.
_KOREAN_TERMS: Final = [
    "이메일",
    "메일",
    "전화",
    "휴대폰",
    "핸드폰",
    "연락처",
    "주민",
    "카드번호",
    "계좌",
    "비밀번호",
    "주소",
    "생년월일",
    "생일",
    "이름",
    "성명",
    "고객명",
    "성함",
]

_CAMEL_LOWER_UPPER: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CAMEL_ACRONYM: Final = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_LETTER_DIGIT: Final = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_SEPARATORS: Final = re.compile(r"[\W_]+")

_PLAIN_DTYPE: Final = re.compile(
    r"""
    (?:
        U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?(?:\d+)?   # INT, INT4, UBIGINT, int64, uint8
      | DECIMAL | NUMERIC | REAL | FLOAT\d* | DOUBLE(?:\ PRECISION)?
      | DATE(?:32|64)? | TIME(?:TZ|_NS)? | DATETIME(?:64)?
      | TIMESTAMP(?:TZ|_S|_MS|_US|_NS)?
      | BOOL(?:EAN)? | UUID | INTERVAL
    )
    (?:\s*\([\d\s,]*\))?                 # DECIMAL(10,2)
    (?:\[[A-Z0-9_,=/:+\-\s]+\])?         # timestamp[us, tz=UTC], datetime64[ns]
    (?:\s+WITH(?:OUT)?\s+TIME\s+ZONE)?
    """,
    re.VERBOSE,
)
_BOOLEAN_DTYPES: Final = frozenset({"BOOLEAN", "BOOL"})


class Sensitivity(StrEnum):
    SENSITIVE = "sensitive"
    CATEGORICAL = "categorical"
    FREE_TEXT = "free_text"
    PLAIN = "plain"


class ColumnProfile(BaseModel):
    """What ``classify`` needs to know about one column; ``samples`` may hold any type.

    ``distinct_count`` (distinct non-null values), ``row_count`` (non-null rows) and
    ``min_value_count`` (occurrences of the rarest non-null value) must be counted over
    the same rows (the whole table, or the same sample): they decide ``categorical``.
    Counting NULL rows in ``row_count`` would make a sparse column of unique values
    look categorical.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    dtype: str
    samples: tuple[object, ...] = ()
    distinct_count: int | None = Field(default=None, ge=0)
    row_count: int = Field(default=0, ge=0)
    min_value_count: int | None = Field(default=None, ge=0)


def name_tokens(name: str) -> tuple[str, ...]:
    """``customerPhone_no2`` → ``("customer", "phone", "no", "2")``."""
    spaced = _CAMEL_LOWER_UPPER.sub(" ", name)
    spaced = _CAMEL_ACRONYM.sub(" ", spaced)
    spaced = _LETTER_DIGIT.sub(" ", spaced)
    return tuple(token.lower() for token in _SEPARATORS.split(spaced) if token)


def _singular_forms(token: str) -> tuple[str, ...]:
    forms = [token]
    if token.endswith("es"):
        forms.append(token[:-2])
    if token.endswith("s"):
        forms.append(token[:-1])
    return tuple(forms)


def _is_sensitive_token(tokens: tuple[str, ...], index: int) -> bool:
    token = tokens[index]
    previous = tokens[index - 1] if index > 0 else None
    if any(form in _SENSITIVE_TOKENS for form in _singular_forms(token)):
        return True
    if any(stem in token for stem in _SENSITIVE_STEMS):
        return True
    if previous is not None and previous in _SENSITIVE_PAIRS.get(token, ()):
        return True
    if token not in _NAME_TOKENS:
        return False
    if previous is not None and previous in _PERSON_PREFIXES:
        return True
    return token == "name" and index == 0 and set(tokens[1:]) <= _LOCALE_SUFFIXES


def is_sensitive_name(name: str) -> bool:
    """True when the column name says it holds personal or secret data."""
    tokens = name_tokens(name)
    if not tokens or tokens[-1] in _QUALIFIERS:
        return False
    if any(term in name for term in _KOREAN_TERMS):
        return True
    return any(_is_sensitive_token(tokens, index) for index in range(len(tokens)))


def _normalized_dtype(dtype: str) -> str:
    return " ".join(dtype.upper().split())


def is_plain_dtype(dtype: str) -> bool:
    """True for allow-listed numeric, date/time, boolean, UUID and interval dtypes."""
    return _PLAIN_DTYPE.fullmatch(_normalized_dtype(dtype)) is not None


def _is_boolean_dtype(dtype: str) -> bool:
    return _normalized_dtype(dtype) in _BOOLEAN_DTYPES


def sample_text(value: object) -> str | None:
    """A sample as text (bytes decoded as UTF-8); ``None`` when it has no usable text form."""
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
    """True when any sample holds a PII value or a secret (API key, token, …)."""
    for sample in samples:
        text = sample_text(sample)
        if text and (match_pii(text) is not None or match_secret(text) is not None):
            return True
    return False


def _is_categorical(column: ColumnProfile) -> bool:
    """Few distinct values, and either a low distinct/row ratio or every value repeating."""
    distinct, rows = column.distinct_count, column.row_count
    if distinct is None or rows <= 0 or distinct > CATEGORICAL_MAX_DISTINCT:
        return False
    if distinct / rows <= CATEGORICAL_MAX_RATIO:
        return True
    least = column.min_value_count
    return least is not None and least >= CATEGORICAL_MIN_VALUE_COUNT


def _is_label(column: ColumnProfile) -> bool:
    """A short label column of a small lookup table, e.g. ``products.product_name``.

    Every value must be in ``samples`` (distinct count at most the number of samples), so
    the length check sees the whole column, not a sample of it."""
    distinct, rows = column.distinct_count, column.row_count
    if distinct is None or not 0 < rows <= LABEL_MAX_ROWS:
        return False
    tokens = name_tokens(column.name)
    if not tokens or tokens[-1] not in _LABEL_TOKENS or len(column.samples) < distinct:
        return False
    for sample in column.samples:
        text = sample_text(sample)
        if text is None or len(text) > LABEL_MAX_CHARS or len(text.split()) > LABEL_MAX_WORDS:
            return False
    return True


def classify(
    column: ColumnProfile,
    *,
    override: Sensitivity | None = None,
    dataset_pii: bool = False,
) -> Sensitivity:
    """Sensitivity of one column under the design's rule order."""
    if override is not None:
        return override
    sensitive_name = not _is_boolean_dtype(column.dtype) and is_sensitive_name(column.name)
    if sensitive_name or has_pii_sample(column.samples):
        return Sensitivity.SENSITIVE
    if is_plain_dtype(column.dtype):
        return Sensitivity.PLAIN
    if _is_categorical(column):
        return Sensitivity.CATEGORICAL
    if dataset_pii:
        return Sensitivity.SENSITIVE
    return Sensitivity.CATEGORICAL if _is_label(column) else Sensitivity.FREE_TEXT
