"""Mask credentials in text that leaves the process (errors, logs, prompts)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final
from urllib.parse import parse_qsl, quote_plus, unquote, urlsplit, urlunsplit

from arsenal_core.security.patterns import MASK

MIN_SECRET_LEN: Final = 4
"""Shorter secrets are not masked: replacing every `ab` would shred the text."""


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


def _url_passwords(secret: str) -> tuple[str, ...]:
    if "://" not in secret:
        return ()
    try:
        password = urlsplit(secret).password
    except ValueError:
        return ()
    return (password, unquote(password)) if password else ()


def _needles(secrets: Iterable[str]) -> set[str]:
    found: set[str] = set()
    for secret in secrets:
        for needle in (secret, *_url_passwords(secret)):
            if len(needle) >= MIN_SECRET_LEN:
                found.add(needle)
    return found


def _spans(text: str, needles: Iterable[str]) -> list[tuple[int, int]]:
    """Every occurrence of every needle, overlapping ones merged."""
    hits: list[tuple[int, int]] = []
    for needle in needles:
        start = text.find(needle)
        while start != -1:
            hits.append((start, start + len(needle)))
            start = text.find(needle, start + 1)
    merged: list[tuple[int, int]] = []
    for start, end in sorted(hits):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def redact(text: str, secrets: Iterable[str], *, mask: str = MASK) -> str:
    """Mask every secret of 4+ chars (and a URL secret's password) in one pass.

    Overlapping occurrences, of one secret or of several, become a single mask.
    """

    pieces: list[str] = []
    cursor = 0
    for start, end in _spans(text, _needles(secrets)):
        pieces += [text[cursor:start], mask]
        cursor = end
    return "".join(pieces) + text[cursor:]
