"""Keep credentials out of Hasta's error messages.

Error text reaches stderr and the batch ledger, so a source URL's password and
query values, and any Postgres DSN, are masked before they get there. The
masking itself lives in ``arsenal_core.security``; this module keeps Hasta's
names and its URL format.
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import quote_plus

from arsenal_core.security import MASK
from arsenal_core.security import redact as _redact
from arsenal_core.security import redact_url as _redact_url

__all__ = ["MASK", "redact", "redact_url"]

_QUERY_MASK = f"={MASK}"
_ENCODED_QUERY_MASK = f"={quote_plus(MASK)}"


def redact_url(url: str) -> str:
    """``https://u:pw@h/p?token=x`` → ``https://u:***@h/p?token=%2A%2A%2A``.

    Hasta has always percent-encoded the query mask; the core writes it literally.
    Keys come out of the core already encoded (``*`` becomes ``%2A``), and neither
    the host nor the path can hold ``?``, so only the query masks are rewritten.
    """

    head, sep, query = _redact_url(url).partition("?")
    return head + sep + query.replace(_QUERY_MASK, _ENCODED_QUERY_MASK)


def redact(message: str, secrets: Iterable[str]) -> str:
    """Replace every non-trivial secret (and its URL password) in ``message``."""

    return _redact(message, secrets)
