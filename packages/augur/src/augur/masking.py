"""DuckDB 오류 문구에서 값을 가린다.

generate(수정 프롬프트, trace)와 catalog(색인 오류)가 같이 쓴다."""

import re

from arsenal_core.security import mask_pii, mask_secrets

# A single- or double-quoted span in an error line ('' / "" escapes; an unterminated
# quote runs to the end of the line, since DuckDB may cut a long value short).
QUOTED_RE = re.compile(r"'((?:[^']|'')*)(?:'|$)|\"((?:[^\"]|\"\")*)(?:\"|$)")


def _mask_quoted(match: re.Match[str], known: frozenset[str]) -> str:
    single, double = match.group(1), match.group(2)
    quote, body = ("'", single) if single is not None else ('"', double)
    text = body.replace(quote * 2, quote)
    if text.casefold() in known:
        return match.group(0)
    closed = match.group(0).endswith(quote) and len(match.group(0)) > 1
    return f"{quote}***{quote}" if closed else f"{quote}***"


def safe_error(message: str, known: frozenset[str] = frozenset()) -> str:
    """DuckDB 오류 첫 줄에서 값을 가린다. 변환·JSON·CSV 오류는 실제 값을 인용한다
    (`Could not convert string 'kim@example.com' to INT32`). 이 문구는 수정 프롬프트로
    LLM에, trace와 색인 오류로 디스크·터미널에 가므로 모두 이 함수를 거친다.

    따옴표 안의 글자는 ``known``(casefold한 카탈로그 식별자·LLM이 쓴 SQL)에 없으면 모두
    ``***``가 되고, 그 뒤 따옴표 밖의 시크릿 패턴과 PII 패턴도 가린다."""
    lines = message.splitlines()
    if not lines:
        return ""
    line = QUOTED_RE.sub(lambda m: _mask_quoted(m, known), lines[0])
    return mask_pii(mask_secrets(line))
