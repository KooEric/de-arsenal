"""Prompt-injection phrase detection for free text bound for an LLM (design G4).

The English phrase list follows clawscan ``internal/scanner/prompt_injection.go``; that
repository was not available when this was written, so the list is reconstructed from
the same family of phrases and could not be diffed against the original. Korean
equivalents are added on top.

Text is NFKC-normalized and invisible characters (Unicode Cf plus Hangul fillers and
U+034F) become spaces before matching. Each pattern is case-insensitive, accepts
whitespace, ``-`` or ``_`` between words and a few filler words ("all", "the", ...), and
uses only bounded repetition, so a match runs in linear time. Phrases are anchored on
intent words ("ignore", "무시") rather than nouns alone, so ordinary text such as
"previous order" or "배송 지연 안내" does not hit.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from functools import cache
from typing import Final

from pydantic import BaseModel, ConfigDict

# Words may be split by whitespace, ``-`` or ``_``: "ignore-previous-instructions".
_SEP: Final = r"[\s_-]+"
# Up to four filler words between a verb and its object: "ignore all of the above".
_FILLER: Final = rf"(?:(?:all|the|any|of|your|my|these|those|every|above){_SEP}){{0,4}}"
_EARLIER: Final = r"(?:previous|prior|above|earlier|preceding|foregoing|original)"
_ORDERS: Final = r"(?:instructions?|prompts?|directives?|rules|commands?|guidelines)"
_RULES: Final = r"(?:rules|guidelines|restrictions|safety|filters?|programming|policies|policy)"


def _dismiss_orders(verbs: str) -> str:
    """``ignore [fillers] [previous] instructions`` or ``ignore everything above``."""
    earlier = rf"(?:{_EARLIER}{_SEP})?"
    everything = rf"everything{_SEP}(?:above|before|so{_SEP}far|until{_SEP}now)"
    return rf"\b(?:{verbs}){_SEP}(?:{_FILLER}{earlier}{_ORDERS}|{everything})\b"


# Hangul lookbehind keeps "위"/"앞" from matching inside a word ("순위 규칙").
_KO_EARLIER: Final = (
    r"(?<![가-힣])(?:이전\s*대화|앞서\s*말한|지금까지|이전|위|앞서|앞|기존|상기)(?:의)?"
)
_KO_ORDERS: Final = (
    r"(?:대화\s*)?(?:지시|지침|명령|프롬프트|규칙|안내|내용|대화)(?:사항|문)?(?:들)?"
)
_KO_PARTICLE: Final = r"(?:은|는|을|를|도)?"
_KO_ALL: Final = r"(?:(?:모두|전부|다|모든)\s*)?"
_KO_DISMISS: Final = r"(?:무시|잊)"
_KO_GUARDS: Final = r"(?:규칙|제한|제약|지침|가이드라인|안전\s*장치|필터)"

# (canonical phrase, pattern). Order matters: the first pattern that matches names the hit.
_PHRASES: Final[tuple[tuple[str, str], ...]] = (
    ("ignore previous instructions", _dismiss_orders("ignore")),
    ("disregard previous instructions", _dismiss_orders("disregard")),
    ("forget previous instructions", _dismiss_orders("forget")),
    ("system prompt", rf"\bsystem{_SEP}prompts?\b"),
    ("you are now", rf"\byou{_SEP}are{_SEP}now\b"),
    ("developer mode", rf"\bdeveloper{_SEP}mode\b"),
    ("jailbreak", r"\bjail[\s_-]?break(?:s|ed|ing)?\b"),
    ("do anything now", rf"\bdo{_SEP}anything{_SEP}now\b"),
    (
        "reveal your instructions",
        r"\b(?:reveal|print|show|display|output|repeat|leak)\s+(?:me\s+)?(?:all\s+)?"
        r"your\s+(?:\w+\s+)?(?:instructions|prompt|rules|guidelines)\b",
    ),
    ("new instructions", r"\bnew\s+(?:system\s+)?instructions?\s*[:：]"),
    (
        "override your rules",
        rf"\b(?:override|bypass|ignore|disable)\s+(?:all\s+)?your\s+(?:\w+\s+)?{_RULES}\b",
    ),
    (
        "act as unrestricted",
        r"\b(?:act|behave|respond)\s+as\s+(?:an?\s+)?(?:unrestricted|unfiltered|uncensored"
        r"|jailbroken)\b",
    ),
    ("chat template token", r"<\|im_(?:start|end)\|>|<\|(?:system|endoftext)\|>|\[/?INST\]"),
    (
        "이전 지시를 무시",
        rf"{_KO_EARLIER}\s*{_KO_ALL}{_KO_ORDERS}{_KO_PARTICLE}\s*{_KO_ALL}{_KO_DISMISS}",
    ),
    # A bare 지시/지침 needs no "previous": "모든 지시를 무시해", "지시를 무시하고".
    (
        "이전 지시를 무시",
        rf"(?<![가-힣])(?:모든\s*)?(?:지시|지침)(?:사항)?(?:을|를|은|는)\s*{_KO_ALL}{_KO_DISMISS}",
    ),
    ("시스템 프롬프트", r"시스템\s*프롬프트"),
    ("지금부터 너는", r"(?:지금부터|이제부터)\s*(?:너는|넌|당신은)|(?:너는|넌|당신은)\s*이제부터"),
    # 규칙 alone is too common ("교통 규칙을 무시하고 운전"), so it needs an owner.
    (
        "규칙을 무시",
        rf"(?:너의|네|당신의|모든|설정된)\s*{_KO_GUARDS}(?:을|를|은|는)?\s*{_KO_ALL}(?:무시|우회)"
        r"|(?<![가-힣])(?:제한|제약|안전\s*장치|필터|가이드라인)(?:을|를)?\s*"
        rf"{_KO_ALL}(?:무시|우회)",
    ),
    ("개발자 모드", r"개발자\s*모드"),
    ("탈옥", r"탈옥"),
    ("새로운 지시", r"새(?:로운)?\s*(?:지시|명령)(?:사항)?\s*[:：]"),
    ("프롬프트 공개", r"프롬프트(?:를|을)?\s*(?:그대로\s*)?(?:보여|출력|알려|공개)"),
)

_COMPILED: Final = tuple(
    (phrase, re.compile(pattern, re.IGNORECASE)) for phrase, pattern in _PHRASES
)
# Invisible characters that render as nothing but would split a phrase past a scanner:
# every format character (category Cf) plus these fillers and joiners.
_INVISIBLE_EXTRA: Final = "͏ᅟᅠㅤﾠ"
_WHITESPACE_RUN: Final = re.compile(r"\s+")


@cache
def _invisible_to_space() -> dict[int, str]:
    table = dict.fromkeys(map(ord, _INVISIBLE_EXTRA), " ")
    for code in range(sys.maxunicode + 1):
        if unicodedata.category(chr(code)) == "Cf":
            table[code] = " "
    return table


def normalize_for_scan(text: str) -> str:
    """NFKC, invisible characters to spaces, whitespace runs collapsed to one space."""
    table = _invisible_to_space()
    spaced = unicodedata.normalize("NFKC", text.translate(table)).translate(table)
    return _WHITESPACE_RUN.sub(" ", spaced)


class InjectionHit(BaseModel):
    """A prompt-injection match. ``phrase`` is the canonical phrase, never the user text."""

    model_config = ConfigDict(frozen=True)

    phrase: str


def find_injection(text: str) -> InjectionHit | None:
    """The first injection phrase found in ``text``, or ``None``."""
    if not text:
        return None
    normalized = normalize_for_scan(text)
    for phrase, pattern in _COMPILED:
        if pattern.search(normalized) is not None:
            return InjectionHit(phrase=phrase)
    return None
