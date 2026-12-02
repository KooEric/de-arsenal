"""Egress boundary: shared secret/PII patterns and redaction for outbound text."""

from arsenal_core.security.patterns import (
    MASK,
    Pattern,
    load_patterns,
    mask_pii,
    match_pii,
    match_secret,
)
from arsenal_core.security.redact import redact, redact_url

__all__ = [
    "MASK",
    "Pattern",
    "load_patterns",
    "mask_pii",
    "match_pii",
    "match_secret",
    "redact",
    "redact_url",
]
