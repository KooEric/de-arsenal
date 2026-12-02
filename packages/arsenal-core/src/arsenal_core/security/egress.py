"""What may cross the egress boundary to an LLM: schema view and value previews (G3, G4)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from arsenal_core.security.injection import find_injection
from arsenal_core.security.patterns import MASK
from arsenal_core.security.sensitivity import ColumnProfile, Sensitivity, sample_text

FREE_TEXT_PREVIEW_CHARS: Final = 40


class LlmColumn(BaseModel):
    """One column as an LLM may see it; ``samples`` only for categorical columns."""

    model_config = ConfigDict(frozen=True)

    name: str
    dtype: str
    samples: tuple[str, ...] = ()


def _llm_samples(samples: tuple[object, ...]) -> tuple[str, ...]:
    """Stringified samples; ``None``, unprintable and injection-looking values are dropped."""
    texts = (sample_text(sample) for sample in samples)
    return tuple(text for text in texts if text is not None and find_injection(text) is None)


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
    if len(text) <= FREE_TEXT_PREVIEW_CHARS:
        return text
    return text[:FREE_TEXT_PREVIEW_CHARS] + "…"


def preview_value(value: object, sensitivity: Sensitivity) -> str:
    """A cell as it may be shown: sensitive masked, free text cut and injection hidden.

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
    return text
