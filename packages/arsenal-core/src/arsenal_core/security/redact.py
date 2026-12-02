"""Mask credentials in text that leaves the process (errors, logs, prompts)."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import parse_qsl, quote_plus, urlsplit, urlunsplit

from arsenal_core.security.patterns import MASK

_MIN_SECRET: int = 4


def redact_url(url: str, *, mask: str = MASK) -> str:
    """``https://u:pw@h/p?token=x`` → ``https://u:***@h/p?token=***``; unparsable → ``mask``."""

    try:
        parts = urlsplit(url)
    except ValueError:
        return mask
    netloc = parts.netloc
    if "@" in netloc:
        userinfo, host = netloc.rsplit("@", 1)
        user = userinfo.split(":", 1)[0]
        netloc = f"{user}:{mask}@{host}" if ":" in userinfo else f"{user}@{host}"
    # Keys stay percent-encoded; the mask is inserted literally so it stays readable.
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = "&".join(f"{quote_plus(key)}={mask}" for key, _ in pairs)
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _url_password(secret: str) -> str | None:
    if "://" not in secret:
        return None
    try:
        return urlsplit(secret).password
    except ValueError:
        return None


def _needles(secrets: Iterable[str]) -> list[str]:
    found: set[str] = set()
    for secret in secrets:
        for needle in (secret, _url_password(secret)):
            if needle and len(needle) >= _MIN_SECRET:
                found.add(needle)
    return sorted(found, key=lambda needle: (-len(needle), needle))


def redact(text: str, secrets: Iterable[str], *, mask: str = MASK) -> str:
    """Replace every secret of 4+ chars (and a URL secret's password), longest first."""

    for needle in _needles(secrets):
        text = text.replace(needle, mask)
    return text
