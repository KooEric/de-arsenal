"""Egress boundary: secret/PII patterns, redaction, and column sensitivity."""

from arsenal_core.security.overrides import Overrides, load_overrides
from arsenal_core.security.patterns import (
    MASK,
    Pattern,
    load_patterns,
    mask_pii,
    match_pii,
    match_secret,
)
from arsenal_core.security.redact import redact, redact_url
from arsenal_core.security.sensitivity import (
    CATEGORICAL_MAX_DISTINCT,
    CATEGORICAL_MAX_RATIO,
    ColumnProfile,
    Sensitivity,
    classify,
)

__all__ = [
    "CATEGORICAL_MAX_DISTINCT",
    "CATEGORICAL_MAX_RATIO",
    "MASK",
    "ColumnProfile",
    "Overrides",
    "Pattern",
    "Sensitivity",
    "classify",
    "load_overrides",
    "load_patterns",
    "mask_pii",
    "match_pii",
    "match_secret",
    "redact",
    "redact_url",
]
