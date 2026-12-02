"""What may cross the egress boundary to an LLM: schema view and value previews (G3, G4)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from arsenal_core.security.injection import find_injection
from arsenal_core.security.patterns import MASK, mask_pii, mask_secrets, match_pii, match_secret
from arsenal_core.security.sensitivity import ColumnProfile, Sensitivity, sample_text

FREE_TEXT_PREVIEW_CHARS: Final = 40
LLM_SAMPLE_MAX_CHARS: Final = 100

# C0/C1 controls (newlines, ANSI escapes) and bidi overrides could forge rows or move the
# terminal cursor, so they become spaces in anything shown or sent.
_UNSAFE_CHARS: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def printable(text: str) -> str:
    """``text`` with control and bidi characters replaced by spaces, safe for a terminal."""
    return _UNSAFE_CHARS.sub(" ", text)


def _masked(text: str) -> str:
    """Secrets and PII masked, then made printable (before any truncation)."""
    return printable(mask_pii(mask_secrets(text)))


class LlmColumn(BaseModel):
    """One column as an LLM may see it; ``samples`` only for categorical columns."""

    model_config = ConfigDict(frozen=True)

    name: str
    dtype: str
    samples: tuple[str, ...] = ()


def _llm_sample(sample: object) -> str | None:
    """A categorical sample safe to send, or ``None`` to drop it."""
    text = sample_text(sample)
    if text is None or len(text) > LLM_SAMPLE_MAX_CHARS:
        return None
    if find_injection(text) is not None:
        return None
    if match_pii(text) is not None or match_secret(text) is not None:
        return None
    return printable(text)


def _llm_samples(samples: tuple[object, ...]) -> tuple[str, ...]:
    """Stringified samples; ``None``, unprintable, over-long, PII, secret and
    injection-looking values are dropped."""
    texts = (_llm_sample(sample) for sample in samples)
    return tuple(text for text in texts if text is not None)


def llm_columns(
    columns: Sequence[tuple[ColumnProfile, Sensitivity]],
) -> tuple[LlmColumn, ...]:
    """The allow-listed schema view: name and dtype always, samples only if categorical."""
    return tuple(
        LlmColumn(
            name=profile.name,
            dtype=profile.dtype,
            samples=_llm_samples(profile.samples) if sensitivity is Sensitivity.CATEGORICAL else (),
        )
        for profile, sensitivity in columns
    )


def _free_text_preview(text: str) -> str:
    if find_injection(text) is not None:
        return f"[의심 텍스트 생략: {len(text)}자]"
    shown = _masked(text)
    if len(shown) <= FREE_TEXT_PREVIEW_CHARS:
        return shown
    return shown[:FREE_TEXT_PREVIEW_CHARS] + "…"


def preview_value(value: object, sensitivity: Sensitivity) -> str:
    """A cell as it may be shown: sensitive masked, free text cut and injection hidden.

    Secrets and PII inside any shown text are masked, and control and bidi characters become spaces.
    Never raises: ``None`` and values whose ``__str__`` fails become ``""``.
    """
    if value is None:
        return ""
    if sensitivity is Sensitivity.SENSITIVE:
        return MASK
    text = sample_text(value)
    if text is None:
        return ""
    if sensitivity is Sensitivity.FREE_TEXT:
        return _free_text_preview(text)
    return _masked(text)
